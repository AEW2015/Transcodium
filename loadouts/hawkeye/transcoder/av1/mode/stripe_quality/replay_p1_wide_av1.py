#!/usr/bin/env python3
"""Replay original Blackmagic ProRes packets with the paired 128 KiB P1 AV1 profile."""

import argparse
from itertools import accumulate
import json
from pathlib import Path
from runpy import run_path
import sys

import p1_q118_sixty as sixty
from capture_p1_q118_oracle import camera_packets
from replay_wide_av1_transport import CAPACITY, HAWKEYE, digest, replace
from stage_p1_q116_coeff_timing import coefficient_oracle_parent
from stage_p1_q118_av1 import Q118_CAPS
from stage_p1_wide_av1 import HERE, P1, PROGRESSIVE_WIDE_CAPS, WIDE_CAPS, canonical, sha
from stage_q116_level41_high import CANDIDATE_PREFIX, CONTROL_PREFIX, PREFIX_PROOF, checked_sequence_header
from stage_q116_level41_high import replace_sequence_prefix, retag_control_stream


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


def q116_oracle_identity(profile, oracle_base):
    base, sources = profile["base_id"], profile["source_identity"]
    return sha(canonical(sources)) == base and (
        (base == oracle_base and sources["parent"] == sixty.TRANSPORT_BASE)
        or coefficient_oracle_parent(sources) == oracle_base
    )


def q116_sixty_fixture(profile, packets, receipt_path):
    pinned = HERE / "p1-q116-sixty-oracle.json"
    receipt = json.loads(pinned.read_text())
    if digest(receipt_path) != digest(pinned) or not q116_oracle_identity(profile, receipt["eligible_p1_base_id"]):
        raise ValueError("the sixty-picture q116 oracle must match the paired native profile")
    inputs, timestamps = sixty.checked_inputs(packets)
    if (receipt["submitted_prores_packet_sha256"] != [row["sha256"] for row in inputs]
            or receipt["source_timestamps"] != timestamps):
        raise ValueError("the sixty-picture q116 oracle must preserve the original camera timestamps and bytes")
    return inputs, timestamps


def checked_full_clip(profile, packets, camera_obu, *, received_level41=False):
    quality_path = HERE / "p1-q116-blackmagic-all135-quality.json"
    quality = json.loads(quality_path.read_text())
    scaler_path = HAWKEYE.parents[1] / quality["original_scaler_receipt"]
    opening = json.loads((HERE / "p1-q116-sixty-oracle.json").read_text())
    sources = profile["source_identity"]
    if (not q116_oracle_identity(profile, opening["eligible_p1_base_id"]) or sources["codec_profile"]["qindex"] != 116
            or digest(scaler_path) != quality["original_scaler_receipt_sha256"]):
        raise ValueError("the full clip requires the paired q116 deck and exact scaler proof")

    scaler = json.loads(scaler_path.read_text())
    manifest_path = packets / "fixture.json"
    packet_path = packets / "input.prores"
    manifest = json.loads(manifest_path.read_text())
    timestamps = scaler["source_timestamps"]
    rows = manifest["frames"]
    lengths = [row["bytes"] for row in rows]
    offsets = list(accumulate([0, *lengths]))
    packet_hashes = [row["packet_sha256"] for row in rows]
    if (len(rows) != scaler["frames"] or len(set(packet_hashes)) != len(rows)
            or [row["frame"] for row in rows] != list(range(len(rows)))
            or not all(0 < size <= 4_194_304 for size in lengths)
            or [row["offset"] for row in rows] != offsets[:-1] or offsets[-1] != packet_path.stat().st_size
            or digest(manifest_path) != scaler["original_fixture_sha256"]
            or digest(packet_path) != manifest["demuxed_packet_sha256"]):
        raise ValueError("the original compressed fixture differs from the full-clip scaler replay")
    if (manifest["demuxed_packet_sha256"] != scaler["source_camera_packet_sha256"]
            or manifest["clip_sha256"] != scaler["source_clip_sha256"] or scaler["source_clip_sha256"] != sixty.SOURCE_CLIP_SHA
            or packet_hashes[:sixty.COUNT] != opening["submitted_prores_packet_sha256"]
            or timestamps != [[index * 1001, index * 1001, 1001] for index in range(len(rows))]
            or scaler["source_time_base"] != "1/30000" or scaler["source_fps"] != "30000/1001"):
        raise ValueError("the full clip must preserve every original compressed packet and timestamp")
    if (quality["source_sha256"] != scaler["rtl_1080p_nv12_sha256"]
            or quality["original_clip_sha256"] != scaler["source_clip_sha256"]
            or quality["qindex"] != 116 or quality["retired_frames"] != len(rows)
            or len(quality["packets"]) != len(rows) or quality["distinct_source_pictures"] != len(rows)
            or quality["physical_hardware"] is not False):
        raise ValueError("the AV1 oracle differs from the exact full-clip quality capture")
    decoders = quality["stock_decoded_i420_sha256"]
    if set(decoders) != {"libaom-av1", "libdav1d"} or len(set(decoders.values())) != 1:
        raise ValueError("the full-clip AV1 oracle must agree in both stock decoders")
    output_lengths = [row["bytes"] for row in quality["packets"]]
    capture = camera_obu.read_bytes()
    control = capture
    if received_level41:
        directed = json.loads(PREFIX_PROOF.read_text())["clips"]["camera"]
        if not checked_sequence_header(sources) or sha(capture) != directed["candidate_sha256"]:
            raise ValueError("the full Level 4.1 High capture differs from the proved sequence-header replacement")
        control = replace_sequence_prefix(capture, output_lengths, CANDIDATE_PREFIX, CONTROL_PREFIX)
    if sha(control) != quality["encoded_sha256"]:
        raise ValueError("the AV1 control stream differs from the exact full-clip quality capture")
    frames = camera_packets(control, output_lengths, count=len(rows))
    if frames[:sixty.COUNT] != opening["encoded_oracle_packets"] or not all(0 < n <= CAPACITY for n in output_lengths):
        raise ValueError("the whole-clip AV1 oracle must reproduce the pinned opening sixty packets")
    proof = {
        "source_clip_sha256": scaler["source_clip_sha256"],
        "submitted_packet_sha256": packet_hashes,
        "compressed_input_sha256": manifest["demuxed_packet_sha256"],
        "input_manifest_sha256": digest(manifest_path),
        "source_time_base": scaler["source_time_base"],
        "source_frame_rate": scaler["source_fps"],
        "expected_hd_nv12_sha256": scaler["rtl_1080p_nv12_sha256"],
        "capture_sha256": quality["encoded_sha256"],
        "stock_decoder_i420_sha256": decoders,
        "quality_receipt_sha256": digest(quality_path),
        "quality_reference": "verified 1080p scaler raster",
        "vmaf_model": quality["vmaf_model"],
        "vmaf": {key: quality["vmaf"][key] for key in ("mean", "p05", "minimum")},
    }
    if received_level41:
        proof.update(control_capture_sha256=proof["capture_sha256"], capture_sha256=sha(capture))
        frames = camera_packets(capture, output_lengths, count=len(rows))
    return rows, frames, timestamps, proof


def paced_bench(testbench, inputs):
    stride = (max(row["bytes"] for row in inputs) + 255) // 256 * 256
    testbench = replace(testbench, "COUNT = 6, INPUT_STRIDE = 4194304,",
                        f"COUNT = {len(inputs)}, INPUT_STRIDE = {stride},")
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


def stage_full_clip(testbench, output, packets, camera_obu, inputs, outputs):
    fixture = output / "fixture"
    fixture.mkdir(parents=True, mode=0o700)
    (fixture / "input.prores").symlink_to(packets / "input.prores")
    (fixture / "expected.obu").symlink_to(camera_obu)
    lines = []
    for field, name, rows in (("input", "input.prores", inputs), ("output", "expected.obu", outputs)):
        lengths = [row["bytes"] for row in rows]
        for signal, values in (("bytes", lengths), ("offsets", list(accumulate([0, *lengths]))[:-1])):
            numbers = ", ".join(map(str, values))
            lines.append(f"localparam int {field}_{signal} [{len(rows)}] = '{{{numbers}}};")
        suffix = "prores" if field == "input" else "obu"
        testbench = replace(testbench, f'$sformatf("%s/frame-%0d.{suffix}",fixture_dir,seq)',
                            f'$sformatf("%s/{name}",fixture_dir)')
        testbench = replace(testbench, f"            loaded = $fread(fixture_{field}s,",
                            f"            if ($fseek(fd, {field}_offsets[seq], 0) != 0)\n"
                            f'                $fatal(1, "failed to seek fixture {field} %d", seq);\n'
                            f"            loaded = $fread(fixture_{field}s,")
    return fixture, "\n".join(lines) + "\n", testbench


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("wide_profile", "packets", "camera_obu", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--oracle-receipt", type=lambda value: Path(value).resolve(), help="source-pinned oracle for the staged quantizer")
    clips = parser.add_mutually_exclusive_group()
    clips.add_argument("--sixty", action="store_true", help="replay the pinned sixty original Blackmagic pictures")
    clips.add_argument("--full-clip", action="store_true", help="replay all original Blackmagic pictures with the paired q116 deck")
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
    level41 = checked_sequence_header(sources)
    wide_caps = sources["c2h_caps"]
    route, testbench = native["native_proof"](project)
    proof = route["proof"]
    if (proof["base_id"] != manifest["base_id"] or sources["packet_capacity_bytes"] != CAPACITY or
            wide_caps not in (WIDE_CAPS, PROGRESSIVE_WIDE_CAPS, Q118_CAPS)):
        raise ValueError("the staged model does not match the paired wide profile")
    if (args.sixty or args.full_clip) and (wide_caps != Q118_CAPS
                       or proof["candidate_preparation_sha256"] != manifest["preparation_sha256"]["model-project"]):
        raise ValueError("the paced clip model requires a verified paired q116 or q118 deck")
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
    packet_sizes = None
    camera_input = native["ORIGINAL"]
    timestamps = None
    if args.full_clip:
        if args.oracle_receipt is not None:
            raise ValueError("the full clip uses the repository's pinned q116 quality receipt")
        inputs, frames, timestamps, full_proof = checked_full_clip(manifest, args.packets, args.camera_obu)
        full_oracle = args.camera_obu
        if level41:
            data = retag_control_stream(args.camera_obu.read_bytes(), [row["bytes"] for row in frames])
            directed = json.loads(PREFIX_PROOF.read_text())["clips"]["camera"]
            if sha(data) != directed["candidate_sha256"] or full_proof["capture_sha256"] != directed["original_sha256"]:
                raise ValueError("the qualified Level 4.1 High prefix differs from the full camera oracle")
            args.output.mkdir(mode=0o700)
            full_oracle = args.output / "level41-high-oracle.obu"
            full_oracle.write_bytes(data)
            full_proof.update(control_capture_sha256=full_proof["capture_sha256"], capture_sha256=sha(data))
        testbench = paced_bench(testbench, inputs)
        fixture, header, testbench = stage_full_clip(testbench, args.output, args.packets, full_oracle, inputs, frames)
        packet_sizes = [row["bytes"] for row in frames]
        proof.update(full_proof, scope="Full original Blackmagic clip through the paired q116 native board RTL model",
                     frames=len(inputs), distinct_source_pictures=len(inputs),
                     model_testbench_sha256=sha(testbench.encode()), codec_profile=sources["codec_profile"],
                     release_hz=1_000_000_000 // board["PERIOD_NS"], source_timestamps=timestamps)
    else:
        oracle.mkdir(parents=True, mode=0o700)
    if wide_caps == Q118_CAPS and not args.full_clip:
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
            testbench = paced_bench(testbench, inputs)
            camera_input = {**camera_input, "source_packets": inputs}
        frames = receipt["encoded_oracle_packets"]
        packet_sizes = [frame["bytes"] for frame in frames]
        av1 = args.camera_obu.read_bytes()
        count = sixty.COUNT if args.sixty else 6
        if sha(av1) != receipt["camera_obu_sha256"] or camera_packets(av1, packet_sizes, count=count) != frames:
            raise ValueError("wide AV1 oracle bytes differ from the staged proof")
        if level41 and args.sixty:
            proof["control_capture_sha256"] = sha(av1)
            av1 = retag_control_stream(av1, packet_sizes)
            frames = camera_packets(av1, packet_sizes, count=count)
        if level41 and not args.sixty and sha(av1) != sources["av1_sequence_header"]["camera_six_capture_sha256"]:
            raise ValueError("the six-picture oracle differs from the paired Level 4.1 High capture")
        offset = 0
        for index, size in enumerate(packet_sizes):
            (oracle / f"frame-{index}.obu").write_bytes(av1[offset:offset + size])
            offset += size
        route["encoded_oracles"] = {"frames": frames}
        proof.update(scope=f"Six original Blackmagic ProRes LT packets through the P1 q{qindex} 128 KiB native board model",
                     codec_profile=sources["codec_profile"], capture_sha256=sha(av1),
                     stock_decoder_i420_sha256=receipt["stock_decoded_i420_sha256"])
        if args.sixty:
            proof.update(scope=f"Sixty consecutive original Blackmagic ProRes LT packets through the q{qindex} native board model",
                         frames=count, distinct_source_pictures=count, release_hz=1_000_000_000 // board["PERIOD_NS"],
                         source_clip_sha256=sixty.SOURCE_CLIP_SHA,
                         submitted_packet_sha256=receipt["submitted_prores_packet_sha256"],
                         model_testbench_sha256=sha(testbench.encode()), expected_hd_nv12_sha256=sixty.SCALER_CAPTURE_SHA,
                         source_time_base=receipt["source_time_base"], source_frame_rate=receipt["fps"], source_timestamps=timestamps,
                         input_manifest_sha256=sixty.INPUT_MANIFEST_SHA, campaign_oracle_sha256=digest(args.oracle_receipt))
    elif not args.full_clip:
        native["split_oracle"](args.camera_obu, oracle)
    if not args.full_clip:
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
    watchdog_ns = ((proof["frames"] + 7) * board["PERIOD_NS"] if args.full_clip
                   else 2_100_000_000 if args.sixty else 420_000_000)
    helper["run_logged"]([obj / "Vhawkeye_pio_replay_tb", f"+fixture={fixture}", f"+capture={capture}",
                          "+pace-ns=31250000", f"+timeout-ns={watchdog_ns}"], project, trace)
    result = native["score"](proof, trace, capture, args.ffmpeg, None, packet_sizes=packet_sizes)
    if progressive:
        result["scaler_surface_fences"] = upload["surface_fences"](trace.read_text(), proof["frames"])
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
