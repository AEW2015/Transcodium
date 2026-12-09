#!/usr/bin/env python3
"""Run unchanged Sony AU0 through the live serial decoder, DDR fence and RTL NV12 raster placement."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SURFACE = HERE.parent
sys.path.insert(0, str(SURFACE / "au0_serial_picture"))
import replay_au0_serial_picture as serial
from replay_i420_scale import SCALED_BYTES, SOURCES


TOP = "sony_au0_serial_scale_tb"
SERIAL = SURFACE / "au0_serial_picture" / serial.RESULT
SCALE = SURFACE / "sony-i420-scale.json"
PRESENTATION = SURFACE / "sony-i420-slice-pipeline.json"
SCALE_SINK = HERE / "scale_sink.inc"
BENCH = HERE / f"{TOP}.sv"
SCATTER = HERE / "i420_hd_nv12_scatter.sv"
RESULT = "sony-au0-serial-scale-live.json"


def scaler_driver(source):
    return serial.serial_driver(source).replace(f"V{serial.TOP}", f"V{TOP}").replace(
        '"serial_picture_replay.inc"', '"serial_scale_replay.inc"')


def scaler_include(reader_checker):
    helper = reader_checker.read_text()
    helper = helper[helper.index("Source two_by_two("):helper.index("void launch(")]
    helper = re.sub(r"\bSource\b", "Picture", helper).replace("luma_bytes", "y_bytes")
    helper = helper.replace("Vavc_uhd_i420_scale", f"V{TOP}")
    change = serial.change
    helper = change(helper, "unsigned offers = 0, responses = 0, peak = 0;",
                    "unsigned offers = 0, responses = 0, peak = 0;\n    bool held_return = false;")
    helper = change(helper, "dut.rvalid = !pending.empty() && cycle >= pending.front().due && (!stalled || cycle % 13 >= 3);",
                    "dut.rvalid = held_return || (!pending.empty() && cycle >= pending.front().due && (!stalled || cycle % 13 >= 3));")
    helper = change(helper, "        if (dut.rvalid && dut.rready) {",
                    "        held_return = dut.rvalid && !dut.rready;\n        if (dut.rvalid && dut.rready) {")
    helper = ("constexpr unsigned chroma_bytes = y_bytes / 4, hd_bytes = frame_bytes / 4;\n" + helper)
    text = serial.INC.read_text().replace(f"V{serial.TOP}", f"V{TOP}")
    text = change(text, "dut.awready = dut.wready = dut.bvalid = dut.done_ready = 0;",
                  "dut.awready = dut.wready = dut.bvalid = dut.scale_done_ready = dut.arready = dut.rvalid = dut.nv12_ready = 0;")
    text = change(text, "        memory.advance(dut, cycle);\n        if (dut.done_valid)",
                  """        memory.advance(dut, cycle);
        require(!dut.arvalid && !dut.nv12_valid && !dut.scale_done_valid,
                "scaler touched the DDR raster before the completed write fence");
        if (dut.done_valid)""")
    first = text.index("            for (unsigned hold = 0; hold < 4; ++hold) {")
    after = text.index('            std::cout << "PICTURE "', first)
    text = text[:first] + text[after:]
    text = change(text, "<< last_codec << std::endl;\n            return;",
                  "<< last_codec << std::endl;\n            scale_fenced_picture(dut, memory.received, stock, cycle);\n            return;")
    return helper + SCALE_SINK.read_text() + text


def observe_scale(lines, path, expected_i420, picture):
    line, = [row for row in lines if row.startswith("SCALE ")]
    start, first_ar, final_r, final_output, done, size, placements, bursts, beats, peak = map(int, line.split()[1:])
    serial.require(start == picture["publication_cycle"] and start < first_ar <= final_r < done and
                   first_ar < final_output < done and size == SCALED_BYTES and placements * 2 == size and
                   beats == bursts * 8 == serial.FRAME_BYTES // 32 and 0 < peak <= 4,
                   "scaler completion differs from the actual DDR fence or raster inventory")
    raw = path.read_bytes()
    y = 1920 * 1080
    planar = raw[:y] + raw[y::2] + raw[y + 1::2]
    serial.require(len(raw) == size and sha256(planar).hexdigest() == expected_i420,
                   "actual RTL NV12 placement differs from pinned scaled AU0 I420")
    return {"output_geometry": [1920, 1080], "output_format": "NV12", "output_bytes": size,
            "nv12_sha256": sha256(raw).hexdigest(), "equivalent_i420_sha256": expected_i420,
            "sample_placement_writes": placements, "ddr_read_bursts": bursts, "ddr_read_beats": beats,
            "peak_pending_read_bursts": peak, "scaler_start_cycle": start, "first_ddr_ar_accept_cycle": first_ar,
            "last_ddr_r_accept_cycle": final_r, "last_nv12_write_cycle": final_output,
            "nv12_publication_cycle": done, "nv12_scale_latency_cycles": done - start,
            "decoder_completion_cycle": picture["last_decoder_completion_cycle"],
            "ddr_write_fence_cycle": picture["publication_cycle"],
            "write_drain_after_decoder_cycles": start - picture["last_decoder_completion_cycle"]}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "context", "bypass", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    digest = serial.digest
    require = serial.require
    sealed, ingress, source, native, prior, scale, display = (json.loads(path.read_text()) for path in
        (serial.CANDIDATE, serial.LIVE_RECEIPT, serial.ORACLE, serial.NATIVE, SERIAL, SCALE, PRESENTATION))
    annexb, stock = (args.oracle / name for name in ("au0.h264", "stock.i420"))
    vectors = args.native / "private-picture-vectors.txt"
    stock_sha = source["stock_and_instrumented_i420_sha256"]
    require(digest(annexb) == source["annexb_sha256"] == prior["input_annexb_sha256"] and
            digest(stock) == stock_sha == prior["stock_i420_sha256"] and digest(vectors) == sealed["native_vectors_sha256"] and
            digest(args.native / serial.NATIVE.name) == sealed["fresh_native_proof_sha256"] and
            digest(args.context / serial.CANDIDATE.name) == digest(serial.CANDIDATE),
            "original Sony source bytes, vectors or live decoder archive changed")
    inventory = native["native_slice_boundaries"]
    serial.verify_packet(annexb, inventory)
    packets, _ = serial.packet(args, source, inventory[0])
    pps = serial.source_pps(packets)
    selected, = [picture for picture in display["pictures"] if picture["native_au"] == 0]
    require(selected["raster"]["sha256"] == stock_sha and
            all(digest(p) == scale["source_sha256"][p.name] for p in SOURCES) and
            all(digest(p) == prior["sources_sha256"][p.name] for p in (serial.INC, serial.BENCH, serial.FENCE_RTL, *serial.EARLIER)),
            "Sony scaler and temporal source proofs differ")

    args.output.mkdir(mode=0o700)
    serial.check_resources(args.output)
    reader_checker, = (path for path in SOURCES if path.suffix == ".cpp")
    include = args.output / "serial_scale_replay.inc"
    include.write_text(scaler_include(reader_checker))
    lint = args.output / "box-rounding.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/planar_box2_packed.sv"\n')
    model, compiled = serial.compile_model(args, sealed, ingress, model_top=TOP, cpp_driver=scaler_driver,
                                            pps_top=serial.decoder_top,
                                            extra_sources=(lint, *serial.EARLIER, serial.FENCE_RTL, serial.BENCH, BENCH, SCATTER,
                                                           *(path for path in SOURCES if path.suffix == ".sv")))
    require(all(compiled[name] == expected for name, expected in prior["sources_sha256"].items() if name.endswith(".sv")),
            "joined decoder or writer RTL differs from the exact serial control")
    log = args.output / "serial-scale.log"
    written = args.output / "private-ddr-i420.raw"
    with log.open("xb") as out:
        run = subprocess.run([model, vectors, annexb, stock, written, "0"], cwd=args.output,
                             stdout=out, stderr=subprocess.STDOUT, timeout=900)
    lines = log.read_text().splitlines()
    require(run.returncode == 0, lines[-1] if lines else "joined live Sony decode and scaler returned no trace")
    picture = serial.verify(lines, inventory, pps, annexb, written, stock_sha)
    require(json.dumps(picture, sort_keys=True) == json.dumps(prior["observed"], sort_keys=True),
            "joining the scaler changed the serial decoder or DDR fence timing, bytes or terminal states")
    scaled = observe_scale(lines, args.output / "private-1080p.nv12", selected["scaled_i420_sha256"], picture)
    result = {"schema": "hawkeye-sony-au0-serial-scale-live-v1", "physical": False, "native_au": 0,
              "input_annexb_sha256": digest(annexb), "retired_ddr_i420_sha256": digest(written),
              "scale_input": "DDR read data from same-run live RTL decoder writes after the final B fence",
              "output_placement": "RTL byte-strobed write offsets into one modeled NV12 raster",
              "sources_sha256": {**compiled, **{path.name: digest(path) for path in
                                                (include, SCALE_SINK, reader_checker, Path(__file__))}},
              "prior_live_serial_sha256": digest(SERIAL), "prior_scaler_sha256": digest(SCALE),
              "prior_presentation_sha256": digest(PRESENTATION), "replay_log_sha256": digest(log),
              "serial_receipt_matched": True, "observed": scaled}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(next(line for line in lines if line.startswith("SCALE ")))


if __name__ == "__main__":
    main()
