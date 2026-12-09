#!/usr/bin/env python3
"""Stage eight exact Sony retimed RBSP decoders under the original shared picture fence."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[1]
FIRST = AVC / "syntax/native_picture/chroma_first_level"
sys.path.insert(0, str(FIRST))
from replay_au0_slice_schedule import NATIVE, PINS, RTL, digest, linked_model, require
from stage_first_level_live_annexb import ROW, live, serial


TOP = HERE / "sony_au0_parallel_picture_tb.sv"
LIVE_STAGE = FIRST / "sony-au0-first-level-live-annexb-stage.json"
LIVE_SHA = "1187591e800b21e95240ebbaf8cb8983cfc9a61617a94b93792d98b5e02506aa"
SERVICE = FIRST / "sony-au0-first-level-slice-service.json"
SERVICE_SHA = "452b20e67af8a690800b793508d81882c2734607df19786723f8990167b22e48"
ENTROPY = "avc_i_row_cross_entropy.sv"
TRACE_SUFFIX = b"\n/* verilator lint_off DECLFILENAME */\nmodule au0_residual_issue_monitor ("


def source_lanes(vectors, inventory):
    lanes, pps = [], None
    with vectors.open() as data:
        for lane, expected in enumerate(inventory):
            fields = next(data).split()
            au, first_mb, qp, initial, prefix, cabac_start = map(int, fields[:6])
            rbsp = bytes.fromhex(fields[-2])
            count = int(fields[-1])
            require(au == 0 and first_mb == expected["first_mb"] and count == expected["macroblocks"] and
                    len(rbsp) == expected["rbsp_bytes"] and sha256(rbsp).hexdigest() == expected["rbsp_sha256"] and
                    0 <= cabac_start <= prefix <= 18, f"original lane {lane} RBSP or prefix differs")
            fields_pps = fields[6:12]
            if pps is None:
                pps = fields_pps
            else:
                require(fields_pps == pps, "the isolated lane deck requires the original shared Sony PPS matrices")
            lanes.append({"lane": lane, "vcl": lane + 1, "first_mb": first_mb, "last_mb": expected["actual_end_mb"],
                          "macroblocks": count, "slice_qp": qp, "cabac_initial_offset": initial, "prefix_bytes": prefix,
                          "cabac_start_byte": cabac_start, "rbsp_bytes": len(rbsp), "rbsp_sha256": expected["rbsp_sha256"]})
            for _ in range(count):
                next(data)
        require(not data.read().strip(), "extra or unexpected original AU0 vectors")
    require(len(lanes) == 8 and lanes[0]["first_mb"] == 0 and lanes[-1]["last_mb"] == 32399 and
            all(old["last_mb"] + 1 == new["first_mb"] for old, new in zip(lanes, lanes[1:])), "original lane coverage differs")
    return lanes


def source_map(args, rtl, old):
    _, native_manifest, original = linked_model(args.linked, rtl["source_sha256"])
    tests = {name: digest(path) for name, path in original.items() if name.startswith("au0_") and path.suffix == ".sv"}
    sources = {name: path for name, path in original.items() if path.suffix == ".sv" and name not in tests}
    entropy = sources[ENTROPY].read_bytes()
    require(entropy.count(TRACE_SUFFIX) == 1 and b"bind sony_native_row_pixels_tb au0_residual_issue_monitor" in entropy,
            "embedded trace suffix did not match exact native entropy source")
    core, suffix = entropy.split(TRACE_SUFFIX)
    require(core.rstrip().endswith(b"endmodule") and suffix.rstrip().endswith(b"/* verilator lint_on DECLFILENAME */"),
            "decoder/trace separation differs")
    sources[ENTROPY] = args.output / ENTROPY
    sources[ENTROPY].write_bytes(core)
    tests[f"{ENTROPY} embedded trace suffix"] = sha256(TRACE_SUFFIX + suffix).hexdigest()
    row = live.decoder(sources[ROW].read_text()).encode()
    require(sha256(row).hexdigest() == old["source_sha256"][ROW], "forwarded data-error row adapter differs from exact live stage")
    sources[ROW] = args.output / ROW
    sources[ROW].write_bytes(row)
    for path in (*serial.EARLIER, serial.FENCE_RTL):
        require(path.name not in sources and digest(path) == old["source_sha256"][path.name],
                f"shared writer or publication source differs for {path.name}")
        sources[path.name] = path
    sources[TOP.name] = TOP
    return sources, tests, native_manifest


def resource_bounds(lanes):
    rbsp = sum(row["rbsp_bytes"] for row in lanes)
    pixels = 3840 * 2160 * 3 // 2
    stores = 8 * (16 * (3840 // 32) + 2 * 8 * (3840 // 64)) * 8 * 32
    row_syntax_and_pixels = 8 * 240 * (35 + 35 + 256)
    context_bank = 8 * 512 * 7
    writes = pixels // 32
    return {"cabac_and_reconstruction_instances": 8, "shared_ddr_ports": 1, "beat_bytes": 32,
            "original_rbsp_bytes": rbsp, "picture_i420_bytes": pixels, "picture_ddr_write_pairs": writes,
            "shared_ddr_serial_grant_lower_bound_cycles": 2 * writes, "maximum_unreturned_writer_b_credits": 8 * 8,
            "writer_band_payload_storage_bits": stores, "decoder_row_and_syntax_payload_storage_bits": row_syntax_and_pixels,
            "decoder_main_context_payload_storage_bits": context_bank,
            "minimum_known_storage_payload_bits": stores + row_syntax_and_pixels + context_bank,
            "at_30_hz_min_rbsp_bytes_per_second": rbsp * 30, "at_30_hz_min_i420_write_bytes_per_second": pixels * 30,
            "at_32_hz_min_rbsp_bytes_per_second": rbsp * 32, "at_32_hz_min_i420_write_bytes_per_second": pixels * 32,
            "external_ingress_lane_payload_peak_bytes_per_cycle": 8 * 3}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "linked", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--action", choices=("stage", "lint"), default="stage")
    args = parser.parse_args()
    require(digest(RTL) == PINS[RTL] and digest(NATIVE) == PINS[NATIVE] and digest(LIVE_STAGE) == LIVE_SHA and
            digest(SERVICE) == SERVICE_SHA, "sealed independent, live, or latest decoder receipt differs")
    rtl, native, old, service = (json.loads(path.read_text()) for path in (RTL, NATIVE, LIVE_STAGE, SERVICE))
    annexb, stock = (args.oracle / name for name in ("au0.h264", "stock.i420"))
    vectors = args.native / "private-picture-vectors.txt"
    configuration = args.native / "lint.vlt"
    require(digest(configuration) == "e41e5e01091680be50440106bc6d40a6eaa53610c32112d209d8e944d37b3245" and
            digest(vectors) == rtl["source_vectors_sha256"] and digest(annexb) == old["input_annexb_sha256"] and
            digest(stock) == native["stock_i420_sha256"] == service["host_reassembled_full_i420_sha256"],
            "expected unchanged Sony source, vectors and whole stock picture")
    serial.verify_packet(annexb, native["native_slice_boundaries"])
    lanes = source_lanes(vectors, native["native_slice_boundaries"])
    args.output.mkdir(mode=0o700)
    sources, excluded, source_manifest = source_map(args, rtl, old)
    if args.action == "lint":
        helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
        tool = helper["resolve_tool"](args.verilator)
        with (args.output / "lint.log").open("xb") as log:
            subprocess.run([tool, "--lint-only", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--top-module", TOP.stem,
                            f"-I{AVC / 'cabac'}", configuration, *sources.values()], stdout=log, stderr=subprocess.STDOUT,
                           env=helper["verilator_environment"](tool), check=True, timeout=60)
    build = {"top": TOP.stem, "lint_configuration": str(configuration), "include_directory": str(AVC / "cabac"),
             "source_paths": [str(path) for path in sources.values()]}
    (args.output / "parallel-build-inputs.json").write_text(json.dumps(build, indent=2) + "\n")
    result = {"schema": "hawkeye-sony-au0-parallel-retimed-stage-v1", "physical": False, "native_parallel_replayed": False,
              "scope": "Eight original prepacketized RBSP decoders and one existing shared DDR picture fence",
              "lint_passed": args.action == "lint", "clock_domains": 1, "input_annexb_sha256": old["input_annexb_sha256"],
              "input_vectors_sha256": rtl["source_vectors_sha256"], "stock_i420_sha256": native["stock_i420_sha256"],
              "slice_service_receipt_sha256": SERVICE_SHA, "exact_retime_receipt_sha256": PINS[RTL],
              "exact_live_stage_sha256": LIVE_SHA, "prior_linked_decoder_manifest_sha256": source_manifest,
              "lanes": lanes, "resource_bounds": resource_bounds(lanes), "excluded_single_instance_trace_sha256": excluded,
              "source_sha256": {name: digest(path) for name, path in sources.items()}}
    (args.output / "sony-au0-parallel-retimed-stage.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"{args.action} accepted {len(sources)} HDL sources for eight independent Sony slice lanes", flush=True)


if __name__ == "__main__":
    main()
