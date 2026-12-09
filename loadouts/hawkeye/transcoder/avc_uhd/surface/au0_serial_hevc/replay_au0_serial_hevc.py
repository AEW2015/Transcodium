#!/usr/bin/env python3
"""Join original Sony AU0 live decode, downscale and the source-pinned P4 HEVC PCM reader/encoder."""

from argparse import ArgumentParser
import json
from pathlib import Path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SURFACE = HERE.parent
sys.path.insert(0, str(SURFACE / "au0_serial_scale"))
import replay_au0_serial_scale as scale


serial = scale.serial
TOP = "sony_au0_serial_hevc_tb"
P4_BASE = "4dd19d0100b8fe6b3bcf72e70483c765ce8a2088098ad886d521b4868cd68cf2"
LIVE_SCALE = SURFACE / "au0_serial_scale" / scale.RESULT
SONY_TESTS = SURFACE.parents[2] / "tests/sony-native-scaler"
PCM_PROOF = SONY_TESTS / "sony-au1-au2-au0-1080p-av1-hevc.json"
PCM_CHECKER = SONY_TESTS / "hevc_pcm_pack4_tb.cpp"
READER_PROOF = SONY_TESTS.parent / "prores-lt-functional/p4-address/c8-successor-sample-select-directed.json"
PCM_WRAPPER = HERE / "sony_hd_nv12_hevc.sv"
GLUE = HERE / "serial_hevc_glue.svh"
SINK = HERE / "hevc_sink.inc"
RESULT = "sony-au0-serial-hevc-live.json"


def stage_top():
    header = scale.BENCH.read_text().split("\n);", 1)[0].replace(scale.TOP, TOP)
    header = serial.change(header, "    input logic scale_done_ready,\n", "")
    return header + """,
    output logic hevc_start, hevc_arvalid, hevc_rready,
    input logic hevc_arready, hevc_rvalid, hevc_rlast,
    input logic [1:0] hevc_rresp,
    input logic [255:0] hevc_rdata,
    output logic [32:0] hevc_araddr,
    output logic hevc_sample_fire, hevc_sample_last,
    output logic [31:0] hevc_sample_data,
    output logic hevc_bytes_valid, hevc_bytes_last,
    input logic hevc_bytes_ready,
    output logic [31:0] hevc_bytes_data,
    output logic [2:0] hevc_bytes_count,
    output logic hevc_done_valid, hevc_done_error,
    input logic hevc_done_ready
);
""" + GLUE.read_text()


def stage_driver(source):
    return scale.scaler_driver(source).replace(f"V{scale.TOP}", f"V{TOP}").replace(
        '"serial_scale_replay.inc"', '"serial_hevc_replay.inc"')


def stage_include(scaler_checker):
    change = serial.change
    text = scale.scaler_include(scaler_checker).replace(f"V{scale.TOP}", f"V{TOP}")
    checker = PCM_CHECKER.read_text()
    expected = ("namespace pcm_expected {\n" + checker[checker.index("constexpr unsigned width"):checker.index("void tick(")] +
                checker[checker.index("uint8_t sample("):checker.index("\nint main(")])
    first = text.index("void scale_fenced_picture(")
    text = text[:first] + expected + SINK.read_text() + text[first:]
    text = change(text, "dut.awready = dut.wready = dut.bvalid = dut.scale_done_ready = dut.arready = dut.rvalid = dut.nv12_ready = 0;",
                  """dut.awready = dut.wready = dut.bvalid = dut.arready = dut.rvalid = dut.nv12_ready = 0;
    dut.hevc_arready = dut.hevc_rvalid = dut.hevc_rlast = dut.hevc_bytes_ready = dut.hevc_done_ready = 0;""")
    first = text.index("            for (unsigned stall = 0; stall < 4; ++stall) {")
    after = text.index('            std::cout << "SCALE "', first)
    text = text[:first] + text[after:]
    text = change(text, "<< bus.peak << std::endl;\n            return;\n        }\n        tick(dut);\n    }\n    throw std::runtime_error(\"joined Sony scaler",
                  "<< bus.peak << std::endl;\n            encode_fenced_nv12(dut, nv12, cycle);\n            return;\n        }\n        tick(dut);\n    }\n    throw std::runtime_error(\"joined Sony scaler")
    text = change(text, "        if (dut.scale_done_valid) {",
                  """        require(!dut.hevc_arvalid && !dut.hevc_bytes_valid && !dut.hevc_done_valid,
                "native HEVC accessed an uncommitted NV12 surface");
        if (dut.scale_done_valid) {""")
    return change(text, "!dut.arvalid && !dut.nv12_valid && !dut.scale_done_valid,",
                  "!dut.arvalid && !dut.nv12_valid && !dut.scale_done_valid && !dut.hevc_arvalid && !dut.hevc_bytes_valid,")


def pcm_sources(project, pcm):
    prep = json.loads((project / "preparation.json").read_text())
    require = serial.require
    require(prep["expected_base_id"] == P4_BASE and prep["boot_persona_id"] == 4, "expected the sealed P4 model project")
    reader = json.loads(READER_PROOF.read_text())["candidate_reader_sha256"]
    expected = {key: value for key, value in pcm["source_sha256"].items() if key != PCM_CHECKER.name}
    expected.update({"nv12_coding_unit_reader_window_avc4.sv": reader,
                     "pcm_coding_unit_reader_avc4.sv": "d148379b6ac82981efd96a1330ce53ed2061c63d71e678e2dea7505e5bddb46d"})
    paths = [project / "codec-rtl" / name for name in expected]
    require(all(serial.digest(path) == expected[path.name] == prep["direct_files"][f"codec-rtl/{path.name}"] for path in paths) and
            serial.digest(PCM_CHECKER) == pcm["source_sha256"][PCM_CHECKER.name], "P4 reader, encoder, ROM or PCM oracle changed")
    return paths


def verify_hevc(lines, path, scale_cycle, prior):
    line, = [row for row in lines if row.startswith("HEVC ")]
    start, ar, final_r, final_sample, final_byte, completed, reads, retired, peak, words, size = map(int, line.split()[1:])
    serial.require(start == scale_cycle and start < ar <= final_r < final_sample < final_byte < completed and
                   reads == retired == 97_920 and 0 < peak <= 8 and words == 783_360 and size == prior["bytes"] and
                   path.stat().st_size == size and serial.digest(path) == prior["sha256"],
                   "joined P4 packet, native DDR reads or completion differ from the sealed Sony PCM result")
    return {"encoder_start_cycle": start, "first_encoder_ar_cycle": ar, "last_encoder_r_cycle": final_r,
            "last_packed_sample_cycle": final_sample, "last_encoded_word_cycle": final_byte, "publication_cycle": completed,
            "encoder_elapsed_cycles": completed - start, "nv12_reads": reads, "nv12_read_responses": retired,
            "peak_pending_nv12_reads": peak, "coded_input_words": words, "encoded_bytes": size, "bitstream_sha256": prior["sha256"]}


def decode(args, packet, scaled):
    work = args.output
    ffmpeg = shutil.which(args.ffmpeg)
    dec265 = shutil.which(args.dec265)
    serial.require(ffmpeg and dec265, "both independent HEVC decoders are required")
    ff_out, de_out = work / "ffmpeg.i420", work / "libde265.i420"
    for command, log in (([ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-threads", "1", "-f", "hevc", "-i", packet,
                            "-pix_fmt", "yuv420p", "-f", "rawvideo", "-threads", "1", ff_out], "ffmpeg.log"),
                         ([dec265, "-q", "-t", "1", "-o", de_out, packet], "libde265.log")):
        with (work / log).open("xb") as out:
            subprocess.run(command, check=True, stdout=out, stderr=subprocess.STDOUT, timeout=90)
    hashes = {"ffmpeg": serial.digest(ff_out), "libde265": serial.digest(de_out)}
    serial.require(all(value == scaled["equivalent_i420_sha256"] for value in hashes.values()) and
                   all(path.stat().st_size == scaled["output_bytes"] for path in (ff_out, de_out)),
                   "different visible 1080p samples from independent HEVC decoders")
    return hashes


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "context", "bypass", "p4_project", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    for name in ("verilator", "ffmpeg", "dec265"):
        parser.add_argument(f"--{name}", default=name)
    args = parser.parse_args()
    digest, require = serial.digest, serial.require
    original, native, parent, ingress, serial_control, scale_control, prior_pcm = (json.loads(path.read_text()) for path in
        (serial.ORACLE, serial.NATIVE, serial.CANDIDATE, serial.LIVE_RECEIPT, scale.SERIAL, LIVE_SCALE, PCM_PROOF))
    read_encode = pcm_sources(args.p4_project, prior_pcm["hevc"])
    prior_frame, = [prior_pcm["hevc"]["frames"][index] for index, row in enumerate(prior_pcm["surfaces"]) if row["native_au"] == 0]
    annexb, stock = (args.oracle / name for name in ("au0.h264", "stock.i420"))
    vectors = args.native / "private-picture-vectors.txt"
    stock_sha = original["stock_and_instrumented_i420_sha256"]
    require(digest(annexb) == original["annexb_sha256"] == scale_control["input_annexb_sha256"] and
            digest(stock) == stock_sha == serial_control["stock_i420_sha256"] and digest(vectors) == parent["native_vectors_sha256"] and
            digest(args.native / serial.NATIVE.name) == parent["fresh_native_proof_sha256"] and
            digest(args.context / serial.CANDIDATE.name) == digest(serial.CANDIDATE), "original Sony AU0 and exact decoder archives differ")
    inventory = native["native_slice_boundaries"]
    serial.verify_packet(annexb, inventory)
    tests, _ = serial.packet(args, original, inventory[0])
    pps = serial.source_pps(tests)

    args.output.mkdir(mode=0o700)
    serial.check_resources(args.output)
    checker, = (p for p in scale.SOURCES if p.suffix == ".cpp")
    require(all(digest(p) == scale_control["sources_sha256"][p.name] for p in (checker, scale.SCALE_SINK, scale.BENCH, scale.SCATTER)),
            "exact prior live Sony scale sources differ")
    top = args.output / f"{TOP}.sv"
    top.write_text(stage_top())
    include = args.output / "serial_hevc_replay.inc"
    include.write_text(stage_include(checker))
    roms = args.output / "codec-rtl"
    roms.mkdir()
    for path in read_encode:
        if path.suffix == ".hex":
            shutil.copyfile(path, roms / path.name)
    lint = args.output / "box-rounding.vlt"
    lint.write_text('`verilator_config\n' + ''.join(f'lint_off -rule UNUSEDSIGNAL -file "*/{name}.sv"\n' for name in
                    ("planar_box2_packed", "pcm_coding_unit_reader_avc4", "nv12_coding_unit_reader_window_avc4")))
    extra = (lint, *serial.EARLIER, serial.FENCE_RTL, serial.BENCH, scale.BENCH, scale.SCATTER, PCM_WRAPPER, top,
             *(path for path in (*scale.SOURCES, *read_encode) if path.suffix == ".sv"))
    model, compiled = serial.compile_model(args, parent, ingress, model_top=TOP, cpp_driver=stage_driver,
                                            pps_top=serial.decoder_top, extra_sources=extra)
    require(all(compiled[name] == sha for name, sha in scale_control["sources_sha256"].items() if name.endswith(".sv")),
            "joined Sony decoder, write fence and scaler changed")
    captured, log = (args.output / name for name in ("private-ddr-i420.raw", "serial-hevc.log"))
    with log.open("xb") as stream:
        run = subprocess.run([model, vectors, annexb, stock, captured, "0"], cwd=args.output,
                             stdout=stream, stderr=subprocess.STDOUT, timeout=900)
    lines = log.read_text().splitlines()
    require(run.returncode == 0, lines[-1] if lines else "live Sony HEVC path produced no trace")
    decoder = serial.verify(lines, inventory, pps, annexb, captured, stock_sha)
    scaled = scale.observe_scale(lines, args.output / "private-1080p.nv12", scale_control["observed"]["equivalent_i420_sha256"], decoder)
    require(json.dumps(decoder, sort_keys=True) == json.dumps(serial_control["observed"], sort_keys=True) and
            scaled == scale_control["observed"], "joining the encoder changed existing decoder or scaler results")
    packet = args.output / "sony-au0-live-pcm.hevc"
    encoded = verify_hevc(lines, packet, scaled["nv12_publication_cycle"], prior_frame)
    decoded = decode(args, packet, scaled)
    result = {"schema": "hawkeye-sony-au0-serial-hevc-live-v1", "physical": False, "native_au": 0,
              "encoded_access_units": 1, "codec": "HEVC Main all-IDR I_PCM", "p4_reader_encoder_base": P4_BASE,
              "input_annexb_sha256": digest(annexb), "nv12_input": "same-run committed RTL placements in modeled DDR",
              "serial_control_matched": True, "downscale_control_matched": True, "scale": scaled,
              "encode": {**encoded, "independent_decoded_i420_sha256": decoded},
              "prior_serial_scale_sha256": digest(LIVE_SCALE), "prior_standalone_pcm_sha256": digest(PCM_PROOF),
              "p4_preparation_sha256": digest(args.p4_project / "preparation.json"), "model_log_sha256": digest(log),
              "sources_sha256": {**compiled, **{p.name: digest(p) for p in (*read_encode, include, GLUE, SINK, PCM_CHECKER, Path(__file__))}}}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(next(row for row in lines if row.startswith("HEVC ")))


if __name__ == "__main__":
    main()
