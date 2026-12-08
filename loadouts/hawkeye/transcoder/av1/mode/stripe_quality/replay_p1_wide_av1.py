#!/usr/bin/env python3
"""Replay six original ProRes packets with the paired 128 KiB P1 AV1 profile."""

import argparse
import json
from pathlib import Path
from runpy import run_path
import sys

from capture_p1_q118_oracle import camera_packets
from replay_wide_av1_transport import CAPACITY, HAWKEYE, digest, replace
from stage_p1_q118_av1 import Q118_CAPS
from stage_p1_wide_av1 import P1, PROGRESSIVE_WIDE_CAPS, WIDE_CAPS, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("wide_profile", "packets", "camera_obu", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--oracle-receipt", type=lambda value: Path(value).resolve(), help="source-pinned oracle receipt for q118")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()

    # Reuse the native camera fixture, byte checks, decoder checks and timing scorer.
    old_path = sys.path[:]
    sys.path.insert(0, str(P1))
    native = run_path(str(P1 / "replay_p1_stripe.py"))
    functional = HAWKEYE / "tests/prores-lt-functional"
    upload = run_path(str(functional / "compare_p1_upload_width.py"))
    sys.path[:] = old_path
    project = args.wide_profile / "model-project"
    manifest = json.loads((args.wide_profile / "profile.json").read_text())
    if manifest["linux_profile"].get("keyframe_policy") != "all-intra":
        raise ValueError("expected the wide profile with the all-intra Linux scheduler")
    sources = manifest["source_identity"]
    wide_caps = sources["c2h_caps"]
    route, testbench = native["native_proof"](project)
    proof = route["proof"]
    if (proof["base_id"] != manifest["base_id"] or sources["packet_capacity_bytes"] != CAPACITY or
            wide_caps not in (WIDE_CAPS, PROGRESSIVE_WIDE_CAPS, Q118_CAPS)):
        raise ValueError("the staged model does not match the paired wide profile")
    progressive = wide_caps in (PROGRESSIVE_WIDE_CAPS, Q118_CAPS)
    testbench = replace(testbench, "OUTPUT_STRIDE = 65536;", f"OUTPUT_STRIDE = {CAPACITY};")
    testbench = replace(testbench, "row.output_capacity = 65536;", f"row.output_capacity = {CAPACITY};")
    if progressive:
        testbench = upload["wide_bench"](testbench)
        testbench += "\n" + (functional / "p1_surface_fence_probe.sv").read_text()
    testbench = replace(testbench, '        if (value != 32\'h48444332) $fatal(1, "C2H signature missing");', f"""        if (value != 32'h48444332) $fatal(1, "C2H signature missing");
        bar_read(32'h488, value);
        if (value != 32'h{wide_caps:08x}) $fatal(1, "wide C2H capability missing");
        bar_write(32'h488, 0);
        bar_read(32'h488, value);
        if (value != 32'h{wide_caps:08x}) $fatal(1, "C2H capability is not read-only");""")
    proof.update(scope="Six original Blackmagic ProRes LT packets through the P1 q120 128 KiB native board model",
                 model_testbench_sha256=sha(testbench.encode()), packet_capacity_bytes=CAPACITY,
                 c2h_read_only_caps=f"0x{wide_caps:08x}", h2c_request_bytes=256 if progressive else 128)
    board = native["BOARD"]
    oracle = args.output / "oracle"
    oracle.mkdir(parents=True, mode=0o700)
    packet_sizes = None
    if wide_caps == Q118_CAPS:
        if args.oracle_receipt is None or digest(args.oracle_receipt) != sources["oracle_receipt_sha256"]:
            raise ValueError("q118 replay requires the staged oracle receipt")
        receipt = json.loads(args.oracle_receipt.read_text())
        frames = receipt["encoded_oracle_packets"]
        packet_sizes = [frame["bytes"] for frame in frames]
        av1 = args.camera_obu.read_bytes()
        if sha(av1) != receipt["camera_obu_sha256"] or camera_packets(av1, packet_sizes) != frames:
            raise ValueError("q118 oracle bytes differ from the staged proof")
        offset = 0
        for index, size in enumerate(packet_sizes):
            (oracle / f"frame-{index}.obu").write_bytes(av1[offset:offset + size])
            offset += size
        route["encoded_oracles"] = {"frames": frames}
        proof.update(scope="Six original Blackmagic ProRes LT packets through the P1 q118 128 KiB native board model",
                     codec_profile=sources["codec_profile"], capture_sha256=receipt["camera_obu_sha256"],
                     stock_decoder_i420_sha256=receipt["stock_decoded_i420_sha256"])
    else:
        native["split_oracle"](args.camera_obu, oracle)
    fixture, header = board["stage"](native["ORIGINAL"], route, args.packets, oracle, args.output)
    (args.output / "fixed_hevc_fixture.svh").write_text(header)
    bench = args.output / "board_tb.sv"
    bench.write_text(testbench)
    (args.output / "model-proof.json").write_text(json.dumps(proof, indent=2) + "\n")
    if args.prepare_only:
        return

    helper = board["HELPER"]
    tool = helper["resolve_tool"](args.verilator)
    obj = args.output / "obj"
    common = board["COMMON"] / "rtl"
    command = [tool, "--binary", "-j", "1", "--Mdir", obj, "--output-split", "10000", "-CFLAGS", "-O2",
               "--timing", "--assert", "-Wno-fatal", "--top-module", "hawkeye_pio_replay_tb", f"-I{args.output}",
               *native["model_sources"](project), common / "ip_model.sv", common / "memory.sv", common / "arria10_pr_avmm_bfm.sv", bench]
    helper["run_logged"](command, project, args.output / "build.log", helper["verilator_environment"](tool))
    capture, trace = args.output / "capture.obu", args.output / "replay.log"
    helper["run_logged"]([obj / "Vhawkeye_pio_replay_tb", f"+fixture={fixture}", f"+capture={capture}",
                          "+pace-ns=31250000", "+timeout-ns=420000000"], project, trace)
    result = native["score"](proof, trace, capture, args.ffmpeg, None, packet_sizes=packet_sizes)
    if progressive:
        result["scaler_surface_fences"] = upload["surface_fences"](trace.read_text())
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
