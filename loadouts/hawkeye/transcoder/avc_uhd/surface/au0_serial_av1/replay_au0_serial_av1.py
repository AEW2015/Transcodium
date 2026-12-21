#!/usr/bin/env python3
"""Run original Sony AU0 through live decode, DDR-fed downscale and the exact a43436 AV1 stripe encoder."""

from argparse import ArgumentParser
from contextlib import chdir
from fractions import Fraction
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SURFACE = HERE.parent
AV1_TOOLS = SURFACE.parents[1] / "av1/mode/stripe_quality"
sys.path[:0] = [str(SURFACE / "au0_serial_scale"), str(AV1_TOOLS)]
import replay_au0_serial_scale as scale
from score_captured_stripe import decoded_digest, score
from stage_q116_level41_high import CANDIDATE_PREFIX, frame_obus


serial = scale.serial
TOP = "sony_au0_serial_av1_tb"
PAIRED = AV1_TOOLS / "p1-q116-level41-high-paired-model-result.json"
LIVE_SCALE = SURFACE / "au0_serial_scale" / scale.RESULT
STRIPE = "codec-rtl/p1-stripe"
ROM = "p1_av1_coeff_cdf_small_seeds.hex"
GLUE = HERE / "serial_av1_glue.svh"
SINK = HERE / "av1_sink.inc"
RESULT = "sony-au0-serial-av1-live.json"


def stage_top():
    header = scale.BENCH.read_text().split("\n);", 1)[0].replace(scale.TOP, TOP)
    header = serial.change(header, "    input logic scale_done_ready,\n", "")
    return header + """,
    output logic av1_start, av1_arvalid, av1_rready,
    input logic av1_arready, av1_rvalid, av1_rlast,
    input logic [1:0] av1_rresp,
    input logic [6:0] av1_rid,
    input logic [255:0] av1_rdata,
    output logic [32:0] av1_araddr,
    output logic [7:0] av1_arlen,
    output logic [6:0] av1_arid,
    output logic av1_stripe_retire,
    output logic [4:0] av1_stripe_index,
    output logic [15:0] av1_left_tile_bytes, av1_right_tile_bytes,
    output logic av1_byte_valid, av1_byte_last,
    input logic av1_byte_ready,
    output logic [7:0] av1_byte,
    output logic av1_done_valid, av1_error,
    input logic av1_done_ready
);
""" + GLUE.read_text()


def stage_driver(source):
    return scale.scaler_driver(source).replace(f"V{scale.TOP}", f"V{TOP}").replace(
        '"serial_scale_replay.inc"', '"serial_av1_replay.inc"')


def stage_include(scaler_checker):
    change = serial.change
    text = scale.scaler_include(scaler_checker).replace(f"V{scale.TOP}", f"V{TOP}")
    first = text.index("void scale_fenced_picture(")
    text = text[:first] + SINK.read_text() + text[first:]
    text = change(text, "dut.awready = dut.wready = dut.bvalid = dut.scale_done_ready = dut.arready = dut.rvalid = dut.nv12_ready = 0;",
                  """dut.awready = dut.wready = dut.bvalid = dut.arready = dut.rvalid = dut.nv12_ready = 0;
    dut.av1_arready = dut.av1_rvalid = dut.av1_rlast = dut.av1_byte_ready = dut.av1_done_ready = 0;""")
    first = text.index("            for (unsigned stall = 0; stall < 4; ++stall) {")
    after = text.index('            std::cout << "SCALE "', first)
    text = text[:first] + text[after:]
    text = change(text, "<< bus.peak << std::endl;\n            return;\n        }\n        tick(dut);\n    }\n    throw std::runtime_error(\"joined Sony scaler",
                  "<< bus.peak << std::endl;\n            encode_fenced_nv12(dut, nv12, cycle);\n            return;\n        }\n        tick(dut);\n    }\n    throw std::runtime_error(\"joined Sony scaler")
    text = change(text, "        if (dut.scale_done_valid) {",
                  """        require(!dut.av1_arvalid && !dut.av1_byte_valid && !dut.av1_done_valid,
                "native AV1 accessed an uncommitted NV12 surface");
        if (dut.scale_done_valid) {""")
    return change(text, "!dut.arvalid && !dut.nv12_valid && !dut.scale_done_valid,",
                  "!dut.arvalid && !dut.nv12_valid && !dut.scale_done_valid && !dut.av1_arvalid && !dut.av1_byte_valid,")


def av1_sources(project, paired):
    preparation = project / "preparation.json"
    prep = json.loads(preparation.read_text())
    require = serial.require
    require(serial.digest(preparation) == paired["paired_preparation_sha256"]["model-project"] and
            prep["expected_base_id"] == paired["base_id"] and paired["base_id"].startswith("a43436fe") and
            prep["direct_files"][f"{STRIPE}/av1_camera_packet_prefix.sv"] == paired["prefix_rtl_sha256"],
            "expected the exact a43436 Level 4.1 High model deck")
    names = [name for name in prep["direct_files"] if name.startswith(f"{STRIPE}/av1_")]
    names.extend(("codec-rtl/av1_tile_range_writer.sv", ROM))
    require(all(serial.digest(project / name) == prep["direct_files"][name] for name in names),
            "an exact a43436 AV1 source, include, or CDF ROM changed")
    return [project / name for name in sorted(names)]


def verify_av1(args, lines, path, start_cycle):
    line, = [row for row in lines if row.startswith("AV1 ")]
    start, ar, final_r, final_byte, completed, reads, retired, peak, stripes, left, right, size = map(int, line.split()[1:])
    serial.require(start == start_cycle and start < ar <= final_r < final_byte < completed and reads == retired == 97_200 and
                   0 < peak <= 16 and stripes == 17 and 0 < left < 65534 and 0 < right < 65534 and
                   left + right < size <= 131072 and path.stat().st_size == size,
                   "AV1 committed-frame receipt does not account for every read, stripe and tile")
    ffmpeg = shutil.which(args.ffmpeg)
    serial.require(ffmpeg, "FFmpeg with the stock libdav1d and libaom AV1 decoders is required")
    parse = run_path(str(AV1_TOOLS.parents[1] / "scan/replay_lossy_range.py"))["obus"]
    serial.require(len(list(frame_obus(path.read_bytes(), CANDIDATE_PREFIX, parse))) == 1, "a43436 packet prefix or extent differs")
    command = [ffmpeg, "-nostdin", "-hide_banner", "-xerror", "-v", "info", "-f", "obu", "-i", path,
               "-c:v", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"]
    headers = subprocess.check_output(command, stderr=subprocess.STDOUT, text=True, timeout=90)
    (args.output / "headers.log").write_text(headers)
    sequence_fields = {"seq_level_idx[0]": "9", "seq_tier[0]": "1",
                       "max_frame_width_minus_1": "1919", "max_frame_height_minus_1": "1079"}
    frame_fields = {"base_q_idx": "116", "frame_type": "0", "show_frame": "1"}
    for field, expected in {**sequence_fields, **frame_fields}.items():
        values = re.findall(rf"\s{re.escape(field)}\s+[01]+\s*=\s*(\d+)", headers)
        valid = set(values) == {expected} if field in sequence_fields else values == [expected]
        serial.require(valid, f"invalid a43436 AV1 header field {field}")
    decoders = {name: decoded_digest(ffmpeg, name, path, scale.SCALED_BYTES) for name in ("libdav1d", "libaom-av1")}
    serial.require(len(set(decoders.values())) == 1, "stock AV1 decoder output does not match")
    quality = args.output / "quality"
    quality.mkdir()
    metrics = score(ffmpeg, path, args.output / "private-1080p.nv12", quality, 1, Fraction(30000, 1001))
    return {"encoder_start_cycle": start, "first_encoder_ar_cycle": ar, "last_encoder_r_cycle": final_r,
            "last_encoded_byte_cycle": final_byte, "publication_cycle": completed, "encoder_elapsed_cycles": completed - start,
            "nv12_read_commands": reads, "nv12_read_responses": retired, "peak_pending_nv12_reads": peak,
            "retired_stripes": stripes, "tile_bytes": [left, right], "encoded_bytes": size, "obu_sha256": serial.digest(path),
            "stock_decoded_i420_sha256": decoders, "one_picture_against_live_nv12": metrics}


def seal(args, compiled, av1_rtl):
    digest, require = serial.digest, serial.require
    original, native, serial_control, scale_control, paired = (json.loads(path.read_text()) for path in
        (serial.ORACLE, serial.NATIVE, scale.SERIAL, LIVE_SCALE, PAIRED))
    annexb = args.oracle / "au0.h264"
    stock_sha = original["stock_and_instrumented_i420_sha256"]
    inventory = native["native_slice_boundaries"]
    tests, _ = serial.packet(args, original, inventory[0])
    pps = serial.source_pps(tests)
    captured, log = (args.output / name for name in ("private-ddr-i420.raw", "serial-av1.log"))
    lines = log.read_text().splitlines()
    decoder = serial.verify(lines, inventory, pps, annexb, captured, stock_sha)
    scaled = scale.observe_scale(lines, args.output / "private-1080p.nv12", scale_control["observed"]["equivalent_i420_sha256"], decoder)
    require(json.dumps(decoder, sort_keys=True) == json.dumps(serial_control["observed"], sort_keys=True) and
            scaled == scale_control["observed"], "joining AV1 changed the previous decoder or scaler observations")
    encoded = verify_av1(args, lines, args.output / "sony-au0-live-q116.obu", scaled["nv12_publication_cycle"])
    result = {"schema": "hawkeye-sony-au0-serial-av1-live-v1", "physical": False, "native_au": 0, "encoded_access_units": 1,
              "codec": "AV1 Main Level 4.1 High tier, qindex 116, two tiles", "av1_base_id": paired["base_id"],
              "input_annexb_sha256": digest(annexb), "nv12_input": "same-run committed RTL placements in modeled DDR",
              "serial_control_matched": True, "downscale_control_matched": True, "scale": scaled, "encode": encoded,
              "prior_serial_scale_sha256": digest(LIVE_SCALE), "av1_paired_model_receipt_sha256": digest(PAIRED),
              "model_log_sha256": digest(log), "sources_sha256": {**compiled, **{p.name: digest(p) for p in
                         (*av1_rtl, args.output / "serial_av1_replay.inc", GLUE, SINK, Path(__file__))}}}
    (args.output / RESULT).write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(next(row for row in lines if row.startswith("AV1 ")))


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "context", "bypass", "av1_project", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    for name in ("verilator", "ffmpeg"):
        parser.add_argument(f"--{name}", default=name)
    args = parser.parse_args()
    digest, require = serial.digest, serial.require
    original, native, parent, ingress, serial_control, scale_control, paired = (json.loads(path.read_text()) for path in
        (serial.ORACLE, serial.NATIVE, serial.CANDIDATE, serial.LIVE_RECEIPT, scale.SERIAL, LIVE_SCALE, PAIRED))
    av1_rtl = av1_sources(args.av1_project, paired)
    annexb, stock = (args.oracle / name for name in ("au0.h264", "stock.i420"))
    vectors = args.native / "private-picture-vectors.txt"
    stock_sha = original["stock_and_instrumented_i420_sha256"]
    require(digest(annexb) == original["annexb_sha256"] == scale_control["input_annexb_sha256"] and
            digest(stock) == stock_sha == serial_control["stock_i420_sha256"] and digest(vectors) == parent["native_vectors_sha256"] and
            digest(args.native / serial.NATIVE.name) == parent["fresh_native_proof_sha256"] and
            digest(args.context / serial.CANDIDATE.name) == digest(serial.CANDIDATE), "original Sony source or decoder archive changed")
    inventory = native["native_slice_boundaries"]
    serial.verify_packet(annexb, inventory)

    args.output.mkdir(mode=0o700)
    serial.check_resources(args.output)
    checker, = (p for p in scale.SOURCES if p.suffix == ".cpp")
    require(all(digest(p) == scale_control["sources_sha256"][p.name] for p in (checker, scale.SCALE_SINK, scale.BENCH, scale.SCATTER)),
            "exact prior live Sony scale verification differs")
    top = args.output / f"{TOP}.sv"
    top.write_text(stage_top())
    include = args.output / "serial_av1_replay.inc"
    include.write_text(stage_include(checker))
    shutil.copyfile(args.av1_project / ROM, args.output / ROM)
    lint = args.output / "av1-camera.vlt"
    lint.write_text('`verilator_config\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/planar_box2_packed.sv"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/av1_tile_range_writer.sv"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/av1_dct_line.sv" -match "*operand_weight_a*"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/av1_dct_line.sv" -match "*operand_weight_b*"\n'
                    'lint_off -rule DECLFILENAME -file "*/av1_dct_line.sv"\n')
    extra = (lint, *serial.EARLIER, serial.FENCE_RTL, serial.BENCH, scale.BENCH, scale.SCATTER, top,
             *(path for path in (*scale.SOURCES, *av1_rtl) if path.suffix == ".sv"))
    with chdir(args.av1_project / STRIPE):
        model, compiled = serial.compile_model(args, parent, ingress, model_top=TOP, cpp_driver=stage_driver,
                                                pps_top=serial.decoder_top, extra_sources=extra)
    require(all(compiled[name] == sha for name, sha in scale_control["sources_sha256"].items() if name.endswith(".sv")),
            "joined Sony decoder, write fence or scaler changed")
    captured, log = (args.output / name for name in ("private-ddr-i420.raw", "serial-av1.log"))
    with log.open("xb") as stream:
        run = subprocess.run([model, vectors, annexb, stock, captured, "0"], cwd=args.output,
                             stdout=stream, stderr=subprocess.STDOUT, timeout=1200)
    lines = log.read_text().splitlines()
    require(run.returncode == 0, lines[-1] if lines else "live Sony AV1 path produced no model trace")
    seal(args, compiled, av1_rtl)


if __name__ == "__main__":
    main()
