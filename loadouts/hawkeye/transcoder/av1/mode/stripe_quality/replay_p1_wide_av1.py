#!/usr/bin/env python3
"""Replay original Blackmagic ProRes packets with the paired 128 KiB P1 AV1 profile."""

import argparse
import json
from pathlib import Path
from runpy import run_path
import sys

import p1_q118_sixty as sixty
from capture_p1_q118_oracle import camera_packets
from replay_wide_av1_transport import CAPACITY, HAWKEYE, digest, replace
from stage_p1_q118_av1 import Q118_CAPS
from stage_p1_wide_av1 import HERE, P1, PROGRESSIVE_WIDE_CAPS, WIDE_CAPS, canonical, sha


def sixty_fixture(profile, packets, receipt):
    sources = profile["source_identity"]
    base = profile["base_id"]
    if (base not in sixty.PARENTS or sources["parent"] != sixty.PARENTS[base] or sha(canonical(sources)) != base
            or sources["oracle_receipt_sha256"] != sixty.SIX_CAMERA_ORACLE_SHA
            or sources["codec_profile"]["range_writer_sha256"] != sixty.WRITER_SHA):
        raise ValueError("the sixty-picture model requires a checked q118 profile with this camera oracle")
    inputs, timestamps = sixty.checked_inputs(packets)
    original = json.loads((HERE / "p1-q118-profile-result.json").read_text())["oracle"]
    normalization = json.loads((HERE / "q118-regular-interval-result.json").read_text())
    expected = {"eligible_p1_base_id": sixty.BASE, "physical_hardware": False, "frames": sixty.COUNT,
                "source_clip_sha256": sixty.SOURCE_CLIP_SHA, "input_manifest_sha256": sixty.INPUT_MANIFEST_SHA,
                "scaler_nv12_sha256": sixty.SCALER_CAPTURE_SHA, "source_time_base": "1/30000",
                "source_timestamps": timestamps, "combined_range_writer_sha256": sixty.WRITER_SHA,
                "model_receipt_sha256": normalization["candidate_result_sha256"],
                "submitted_prores_packet_sha256": [row["sha256"] for row in inputs],
                "qindex": 118, "luma_frequency_window": 22, "chroma_frequency_window": 10, "fps": "30000/1001"}
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError("the sixty-picture q118 oracle differs from the original camera fixture or the active profile")
    if receipt["encoded_oracle_packets"][:6] != original["encoded_oracle_packets"]:
        raise ValueError("the sixty-picture AV1 oracle must start with the six exact original q118 packets")
    decoders = receipt["stock_decoded_i420_sha256"]
    if (set(decoders) != {"libaom-av1", "libdav1d"} or len(set(decoders.values())) != 1
            or any(not 0 < row["bytes"] <= CAPACITY for row in receipt["encoded_oracle_packets"])):
        raise ValueError("invalid sixty-picture packet bounds or decoder evidence")
    return inputs, timestamps


def q116_sixty_fixture(profile, packets, receipt_path):
    sources = profile["source_identity"]
    pinned = HERE / "p1-q116-sixty-oracle.json"
    receipt = json.loads(pinned.read_text())
    if (digest(receipt_path) != digest(pinned) or profile["base_id"] != receipt["eligible_p1_base_id"]
            or sha(canonical(sources)) != profile["base_id"] or sources["parent"] != sixty.TRANSPORT_BASE):
        raise ValueError("the sixty-picture q116 oracle must match the paired native profile")
    inputs, timestamps = sixty.checked_inputs(packets)
    if (receipt["submitted_prores_packet_sha256"] != [row["sha256"] for row in inputs]
            or receipt["source_timestamps"] != timestamps):
        raise ValueError("the sixty-picture q116 oracle must preserve the original camera timestamps and bytes")
    return inputs, timestamps


def sixty_bench(testbench, inputs):
    stride = (max(row["bytes"] for row in inputs) + 255) // 256 * 256
    testbench = replace(testbench, "COUNT = 6, INPUT_STRIDE = 4194304,",
                        f"COUNT = {sixty.COUNT}, INPUT_STRIDE = {stride},")
    testbench = replace(testbench, "row.pts = 64'(seq);", "row.pts = fixture_pts[seq];")
    testbench = replace(testbench, "row.dts = 64'(seq);", "row.dts = fixture_dts[seq];")
    return replace(testbench, "result.pts != 64'(seq) || result.dts != 64'(seq)",
                   "result.pts != fixture_pts[seq] || result.dts != fixture_dts[seq]")


def fixture_timestamps(timestamps):
    lines = []
    for column, name in enumerate(("pts", "dts")):
        values = ", ".join(f"64'd{row[column]}" for row in timestamps)
        lines.append(f"localparam logic [63:0] fixture_{name} [{len(timestamps)}] = '{{{values}}};")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("wide_profile", "packets", "camera_obu", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--oracle-receipt", type=lambda value: Path(value).resolve(), help="source-pinned oracle for the staged quantizer")
    parser.add_argument("--sixty", action="store_true", help="replay the pinned sixty original Blackmagic pictures")
    execution = parser.add_mutually_exclusive_group()
    execution.add_argument("--prepare-only", action="store_true")
    execution.add_argument("--lint-only", action="store_true")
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
    if args.sixty and (wide_caps != Q118_CAPS
                       or proof["candidate_preparation_sha256"] != manifest["preparation_sha256"]["model-project"]):
        raise ValueError("the sixty-picture model requires a verified paired q116 or q118 deck")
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
    camera_input = native["ORIGINAL"]
    timestamps = None
    if wide_caps == Q118_CAPS:
        if args.oracle_receipt is None or (not args.sixty and digest(args.oracle_receipt) != sources["oracle_receipt_sha256"]):
            raise ValueError("the tuned wide replay requires the staged oracle receipt")
        receipt = json.loads(args.oracle_receipt.read_text())
        qindex = sources["codec_profile"].get("qindex", 118)
        if qindex not in (116, 118) or receipt["qindex"] != qindex:
            raise ValueError("the oracle quantizer does not match the prepared wide profile")
        if args.sixty:
            if qindex == 116:
                inputs, timestamps = q116_sixty_fixture(manifest, args.packets, args.oracle_receipt)
            else:
                inputs, timestamps = sixty_fixture(manifest, args.packets, receipt)
            testbench = sixty_bench(testbench, inputs)
            camera_input = {**camera_input, "source_packets": inputs}
        frames = receipt["encoded_oracle_packets"]
        packet_sizes = [frame["bytes"] for frame in frames]
        av1 = args.camera_obu.read_bytes()
        count = sixty.COUNT if args.sixty else 6
        if sha(av1) != receipt["camera_obu_sha256"] or camera_packets(av1, packet_sizes, count=count) != frames:
            raise ValueError("wide AV1 oracle bytes differ from the staged proof")
        offset = 0
        for index, size in enumerate(packet_sizes):
            (oracle / f"frame-{index}.obu").write_bytes(av1[offset:offset + size])
            offset += size
        route["encoded_oracles"] = {"frames": frames}
        proof.update(scope=f"Six original Blackmagic ProRes LT packets through the P1 q{qindex} 128 KiB native board model",
                     codec_profile=sources["codec_profile"], capture_sha256=receipt["camera_obu_sha256"],
                     stock_decoder_i420_sha256=receipt["stock_decoded_i420_sha256"])
        if args.sixty:
            proof.update(scope=f"Sixty consecutive original Blackmagic ProRes LT packets through the q{qindex} native board model",
                         frames=count, distinct_source_pictures=count, release_hz=1_000_000_000 // board["PERIOD_NS"],
                         source_clip_sha256=sixty.SOURCE_CLIP_SHA,
                         submitted_packet_sha256=receipt["submitted_prores_packet_sha256"],
                         model_testbench_sha256=sha(testbench.encode()), expected_hd_nv12_sha256=sixty.SCALER_CAPTURE_SHA,
                         source_time_base=receipt["source_time_base"], source_frame_rate=receipt["fps"], source_timestamps=timestamps,
                         input_manifest_sha256=sixty.INPUT_MANIFEST_SHA, campaign_oracle_sha256=digest(args.oracle_receipt))
    else:
        native["split_oracle"](args.camera_obu, oracle)
    fixture, header = board["stage"](camera_input, route, args.packets, oracle, args.output)
    if timestamps is not None:
        header += fixture_timestamps(timestamps)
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
    mode = ["--lint-only", "--Mdir", obj] if args.lint_only else [
        "--binary", "-j", "1", "--Mdir", obj, "--output-split", "10000", "-CFLAGS", "-O2"]
    command = [tool, *mode,
               "--timing", "--assert", "-Wno-fatal", "--top-module", "hawkeye_pio_replay_tb", f"-I{args.output}",
               *native["model_sources"](project), common / "ip_model.sv", common / "memory.sv", common / "arria10_pr_avmm_bfm.sv", bench]
    helper["run_logged"](command, project, args.output / "build.log", helper["verilator_environment"](tool))
    if args.lint_only:
        return
    capture, trace = args.output / "capture.obu", args.output / "replay.log"
    watchdog_ns = 2_100_000_000 if args.sixty else 420_000_000
    helper["run_logged"]([obj / "Vhawkeye_pio_replay_tb", f"+fixture={fixture}", f"+capture={capture}",
                          "+pace-ns=31250000", f"+timeout-ns={watchdog_ns}"], project, trace)
    result = native["score"](proof, trace, capture, args.ffmpeg, None, packet_sizes=packet_sizes)
    if progressive:
        result["scaler_surface_fences"] = upload["surface_fences"](trace.read_text(), proof["frames"])
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
