#!/usr/bin/env python3
"""Stage and verify the AV1 Level 4.1 High tier packet prefix for q116."""

from argparse import ArgumentParser
from bisect import bisect_right
from collections import Counter, deque
from fractions import Fraction
from itertools import accumulate
import json
from math import ceil
from pathlib import Path
import re
from runpy import run_path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory

from replay_wide_av1_transport import CAPACITY, HAWKEYE, digest, replace
from score_captured_stripe import FRAME_BYTES, decoded_digest
from stage_p1_wide_av1 import canonical, paired_sources, sha


HERE = Path(__file__).resolve().parent
AV1 = HERE.parents[1]
CONTROL = "5e2102db44074bbfa99c8930781460f3094ca8d28706ea82fd3525d40d60646c"
PREFIX_SOURCE = "codec-rtl/p1-stripe/av1_camera_packet_prefix.sv"
CONTROL_SOURCE = "ed783c1aabc7f9d9e03e4cfa3795368ad3123ec65b9ff14aaa0c4fdd121e66c3"
CONTROL_PREFIX = bytes.fromhex("12000a0b00000042abbfc373ffe001")
CANDIDATE_PREFIX = bytes.fromhex("12000a0b0000004eabbfc373ffe001")
PREFIX_PROOF = HERE / "p1-q116-level41-high-prefix-result.json"
PICTURE_SAMPLES = 1920 * 1080
LEVEL_40_MAIN = (12_000_000, 70_778_880, 77_856_768)
LEVEL_41_HIGH = (50_000_000, 141_557_760, 155_713_536)
CADENCES = (Fraction(30000, 1001), Fraction(32), Fraction(40))


def sources(project):
    original = (project / PREFIX_SOURCE).read_bytes()
    if sha(original) != CONTROL_SOURCE:
        raise ValueError("the q116 packet-prefix source differs from the checked control")
    revised = replace(original.decode(),
                      "    localparam logic [PREFIX_BYTES*8-1:0] PREFIX = 120'h1200_0a0b00000042abbfc373ffe001;",
                      """    // Main profile, one operating point, Level 4.1 High tier.
    // Presentation cadence comes from the transport or container.
    localparam logic [4:0] SEQ_LEVEL_IDX = 5'd9;
    localparam logic SEQ_TIER = 1'b1;
    localparam logic [PREFIX_BYTES*8-1:0] PREFIX = {
        56'h1200_0a0b_000000, SEQ_LEVEL_IDX, SEQ_TIER, 2'b10, 56'habbfc373ffe001
    };""")
    return {PREFIX_SOURCE: revised.encode()}


def decoder_removals(count, fps, decode_rate):
    """Resource-availability case for shown keyframes that replace all eight references."""
    pool_size = 10  # Unsignaled initial display delay uses the full ten-buffer pool.
    duration = Fraction(PICTURE_SAMPLES, decode_rate)
    decoder_time = Fraction(70_000, 90_000)
    awaiting_display = deque()
    presentation_start = None
    removals = []
    late = 0
    maximum_pool_use = 0
    for index in range(count):
        # The previous shown keyframe can remain a reference after it is displayed.
        previous_reference = {index - 1} if index else set()
        if presentation_start is not None:
            occupied = previous_reference.union(awaiting_display)
            if len(occupied) == pool_size:
                first_displayable = next(frame for frame in awaiting_display if frame not in previous_reference)
                decoder_time = max(decoder_time, presentation_start + first_displayable / fps)
            while awaiting_display and presentation_start + awaiting_display[0] / fps <= decoder_time:
                awaiting_display.popleft()
        maximum_pool_use = max(maximum_pool_use, len(previous_reference.union(awaiting_display)) + 1)
        removals.append(decoder_time)
        decoder_time += duration
        awaiting_display.append(index)
        if index == pool_size - 1:
            presentation_start = decoder_time
        if presentation_start is not None:
            late += decoder_time > presentation_start + index / fps
    return removals, late, maximum_pool_use


def model_window(packet_sizes, fps, level):
    """Apply Annex E arrival, buffer fullness, and display checks to one access-point suffix."""
    bit_rate, max_display_rate, max_decode_rate = level
    removals, late, pool = decoder_removals(len(packet_sizes), fps, max_decode_rate)
    first_arrivals, last_arrivals = [], []
    bits = [size * 8 for size in packet_sizes]
    cumulative = list(accumulate(bits, initial=0))
    last = Fraction(0)
    for size, removal in zip(bits, removals, strict=True):
        start = max(last, removal - 1)  # Default encoder plus decoder delay is one second.
        first_arrivals.append(start)
        last = start + Fraction(size, bit_rate)
        last_arrivals.append(last)

    minimum_arrival_margin = min(removal - arrival for removal, arrival in zip(removals, last_arrivals, strict=True))
    maximum_fullness = Fraction(0)
    for index, removal in enumerate(removals):
        # Fullness increases only between removals. Measure just before removing a DFG.
        received = bisect_right(last_arrivals, removal)
        partial = (max(0, removal - first_arrivals[received]) * bit_rate
                   if received < len(bits) else 0)
        maximum_fullness = max(maximum_fullness, cumulative[received] + partial - cumulative[index])
    display_ok = max(Fraction(PICTURE_SAMPLES, max_display_rate),
                     Fraction(max_decode_rate, 300 * max_display_rate)) <= 1 / fps
    passes = (minimum_arrival_margin >= 0 and maximum_fullness <= bit_rate and
              not late and pool <= 10 and display_ok and PICTURE_SAMPLES * fps <= max_decode_rate)
    return passes, minimum_arrival_margin, maximum_fullness, late, pool


def stream_model(packet_sizes, fps, level):
    # Every shown keyframe is independently accessible and repeats the same sequence header.
    results = [model_window(packet_sizes[start:], fps, level) for start in range(len(packet_sizes))]
    return {"access_points_checked": len(results), "pass": all(row[0] for row in results),
            "access_points_failed": sum(not row[0] for row in results),
            "minimum_arrival_margin_ms": float(1000 * min(row[1] for row in results)),
            "peak_smoothing_buffer_bits": ceil(max(row[2] for row in results)),
            "maximum_late_pictures_per_access_point": max(row[3] for row in results),
            "peak_frame_pool_slots": max(row[4] for row in results)}


def frame_obus(data, prefix, parse):
    openings = (prefix[:2], prefix[2:])
    group = 0
    for kind, header, payload in parse(data):
        if kind != (2, 1, 6)[group] or header[0] & 4:
            raise ValueError("expected one unextended delimiter, sequence header, and frame in each packet")
        if group < 2 and header + payload != openings[group]:
            raise ValueError("the fixed q116 prefix differs from its specified bytes")
        if group == 2:
            frame = header + payload
            if len(frame) + len(prefix) > CAPACITY:
                raise ValueError("frame exceeds the native packet slot")
            yield frame
        group = (group + 1) % 3
    if group:
        raise ValueError("packet ended before its Frame OBU")


def replace_sequence_prefix(data, packet_sizes, old, new):
    parse = run_path(str(AV1 / "scan/replay_lossy_range.py"))["obus"]
    frames = list(frame_obus(data, old, parse))
    if [len(frame) + len(old) for frame in frames] != list(packet_sizes):
        raise ValueError("the q116 sequence-prefix change differs from the sealed packet extent")
    return b"".join(new + frame for frame in frames)


def retag_control_stream(data, packet_sizes):
    return replace_sequence_prefix(data, packet_sizes, CONTROL_PREFIX, CANDIDATE_PREFIX)


def header_metadata(proof, six_capture):
    return {"seq_level_idx": proof["seq_level_idx"], "seq_tier": proof["seq_tier"],
            "timing": proof["sequence_timing"], "prefix_overlay_id": proof["overlay_id"],
            "prefix_proof_sha256": digest(PREFIX_PROOF), "camera_six_capture_sha256": six_capture}


def checked_sequence_header(identity):
    header = identity.get("av1_sequence_header")
    if header is None:
        return False
    proof = json.loads(PREFIX_PROOF.read_text())
    if (header != header_metadata(proof, header["camera_six_capture_sha256"]) or
            identity["rtl_changes_sha256"].get(PREFIX_SOURCE) != proof["direct_files_sha256"][PREFIX_SOURCE]):
        raise ValueError("the q116 sequence header differs from the validated prefix overlay")
    return True


def verify_headers(ffmpeg, candidate, frames):
    expected_sequence = {"seq_profile": 0, "still_picture": 0, "reduced_still_picture_header": 0,
                         "timing_info_present_flag": 0, "initial_display_delay_present_flag": 0,
                         "operating_points_cnt_minus_1": 0, "operating_point_idc[0]": 0,
                         "seq_level_idx[0]": 9, "seq_tier[0]": 1, "max_frame_width_minus_1": 1919,
                         "max_frame_height_minus_1": 1079, "use_128x128_superblock": 0, "enable_superres": 0}
    expected_frame = {"show_existing_frame": 0, "frame_type": 0, "show_frame": 1,
                      "frame_size_override_flag": 0, "uniform_tile_spacing_flag": 1,
                      "tile_cols_log2": 1, "tile_rows_log2": 0}
    command = [ffmpeg, "-nostdin", "-hide_banner", "-xerror", "-v", "info", "-f", "obu", "-i", candidate,
               "-c:v", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"]
    trace = subprocess.check_output(command, stderr=subprocess.STDOUT, text=True, timeout=90)
    counts = Counter()
    for field, value in re.findall(r"\] \s*\d+\s+(\S+)\s+[01]+\s*=\s*(\d+)\s*$", trace, re.M):
        if field in expected_sequence or field in expected_frame:
            expected = expected_sequence[field] if field in expected_sequence else expected_frame[field]
            if int(value) != expected:
                raise ValueError(f"unexpected q116 trace value for {field}: {value}")
            counts[field] += 1
    if any(counts[field] != frames for field in expected_frame) or any(counts[field] < frames for field in expected_sequence):
        raise ValueError(f"incomplete independent AV1 header trace: {dict(counts)}")


def verify_clip(label, media, receipt_path, output, executable, ffmpeg, parse, control_six):
    receipt = json.loads(receipt_path.read_bytes())
    original = media.read_bytes()
    if sha(original) != receipt["capture_sha256"]:
        raise ValueError(f"{label} differs from the sealed capture")
    frames = list(frame_obus(original, CONTROL_PREFIX, parse))
    packet_sizes = [len(frame) + len(CONTROL_PREFIX) for frame in frames]
    if len(frames) != receipt["frames"]:
        raise ValueError(f"{label} has unexpected frame count")
    if label == "camera" and original[:sum(packet_sizes[:6])] != control_six:
        raise ValueError("the full camera stream differs from the exact paired six-picture model")

    with TemporaryDirectory(prefix=f"{label}-", dir=output) as temporary:
        work = Path(temporary)
        fixture = work / "frame-obus.bin"
        with fixture.open("wb") as stream:
            for frame in frames:
                stream.write(pack("<I", len(frame)))
                stream.write(frame)
        capture = work / "candidate.obu"
        packets, stalls = map(int, subprocess.check_output([executable, fixture, capture], text=True, timeout=90).split())
        candidate = capture.read_bytes()
        if packets != len(frames) or not stalls or list(frame_obus(candidate, CANDIDATE_PREFIX, parse)) != frames:
            raise ValueError(f"{label} changed bytes or ordering outside the sequence header")
        verify_headers(ffmpeg, capture, packets)
        decoded = {codec: decoded_digest(ffmpeg, codec, capture, packets * FRAME_BYTES)
                   for codec in ("libaom-av1", "libdav1d")}
        if decoded != receipt["stock_decoder_i420_sha256"]:
            raise ValueError(f"{label} decoder hashes differ from the sealed reconstruction")

    models = {}
    for rate in CADENCES:
        window = min(len(packet_sizes), ceil(rate))
        models[str(rate)] = {
            "average_mbps": float(Fraction(sum(packet_sizes) * 8 * rate, 1_000_000 * len(packet_sizes))),
            "peak_mbps_over_frame_window": float(Fraction(
                max(sum(packet_sizes[i:i+window]) for i in range(len(packet_sizes) - window + 1)) * 8 * rate,
                1_000_000 * window)),
            "window_frames": window,
            "level_4_0_main": stream_model(packet_sizes, rate, LEVEL_40_MAIN),
            "level_4_1_high": stream_model(packet_sizes, rate, LEVEL_41_HIGH),
        }
        if not models[str(rate)]["level_4_1_high"]["pass"]:
            raise ValueError(f"{label} failed the all-key Annex E resource model at {rate} Hz")
        # Annex A uses the complete Frame OBU size minus 128 overhead bytes.
        compressed_ratio = Fraction(PICTURE_SAMPLES * 15 // 8, max(map(len, frames)) - 128)
        if compressed_ratio < max(Fraction(4, 5), 4 * PICTURE_SAMPLES * rate / LEVEL_41_HIGH[1]):
            raise ValueError(f"{label} frame compression ratio failed Level 4.1 at {rate} Hz")
    if models["32"]["level_4_0_main"]["pass"]:
        raise ValueError(f"{label} did not distinguish the measured 32 Hz control arrival failure")
    return {"original_sha256": sha(original), "candidate_sha256": sha(candidate), "frame_obus_sha256": sha(b"".join(frames)),
            "reference_receipt_sha256": sha(receipt_path.read_bytes()), "frames": packets, "peak_packet_bytes": max(packet_sizes),
            "stalled_output_cycles": stalls, "stock_decoder_i420_sha256": decoded, "cadence_models": models}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("paired", "output", "camera_obu", "camera_receipt", "mixer_obu", "mixer_receipt", "six_obu", "six_receipt"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()

    base, preparation, _ = paired_sources(args.paired)
    source = sources(args.paired / "model-project")
    if (base != CONTROL or source != sources(args.paired / "fit-project") or
            any(deck["direct_files"][PREFIX_SOURCE] != CONTROL_SOURCE for deck in preparation.values())):
        raise ValueError("expected the exact paired q116 5e2102db fit and model source")
    six = json.loads(args.six_receipt.read_bytes())
    six_bytes = args.six_obu.read_bytes()
    if (six["base_id"] != base or six["frames"] != 6 or six["capture_sha256"] != sha(six_bytes) or
            six["candidate_preparation_sha256"] != sha((args.paired / "model-project/preparation.json").read_bytes())):
        raise ValueError("the six-picture model must come from the exact paired control")

    output = args.output
    output.mkdir(mode=0o700)
    staged = output / PREFIX_SOURCE
    staged.parent.mkdir(parents=True)
    staged.write_bytes(source[PREFIX_SOURCE])
    identity = {"parent_base_id": base, "seq_level_idx": 9, "seq_tier": 1,
                "sequence_timing": "external presentation cadence", "direct_files_sha256": {PREFIX_SOURCE: sha(source[PREFIX_SOURCE])}}
    overlay_id = sha(canonical(identity))
    (output / "overlay.json").write_text(json.dumps({"overlay_id": overlay_id, **identity}, indent=2) + "\n")

    tools = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = tools["resolve_tool"](args.verilator)
    ffmpeg = tools["resolve_tool"](args.ffmpeg)
    harness = AV1 / "mode/packet/av1_camera_packet_prefix_tb.cpp"
    bench = output / harness.name
    bench.write_text(replace(harness.read_text(), "size >= 64 * 1024", f"size + 15 > {CAPACITY}"))
    objects = output / "obj"
    with (output / "build.log").open("xb") as log:
        subprocess.run([tool, "--cc", "--exe", "--build", "-j", "1", "-Wall", "--top-module", staged.stem,
                        "--Mdir", objects, staged, bench], env=tools["verilator_environment"](tool),
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    parse = run_path(str(AV1 / "scan/replay_lossy_range.py"))["obus"]
    modules = objects / f"V{staged.stem}"
    clips = {label: verify_clip(label, getattr(args, f"{label}_obu"), getattr(args, f"{label}_receipt"),
                                output, modules, ffmpeg, parse, six_bytes)
             for label in ("camera", "mixer")}
    # A synthetic worst-size run checks the packet cap with finite startup and Annex E removal rules.
    cap = {}
    for rate in CADENCES[1:]:
        result = model_window([CAPACITY] * 1_200, rate, LEVEL_41_HIGH)
        if not result[0] or CAPACITY * 8 * rate >= LEVEL_41_HIGH[0]:
            raise ValueError(f"the native packet cap fails the candidate 4.1 High envelope at {rate} Hz")
        cap[str(rate)] = {"frames": 1_200, "packet_bytes": CAPACITY, "sustained_mbps": float(CAPACITY * 8 * rate / 1_000_000),
                          "minimum_arrival_margin_ms": float(1_000 * result[1]), "pass": True}
    report = {"scope": "Directed q116 prefix RTL, stock decoders and external-cadence Annex A and E checks",
              "physical_hardware": False, "routed_timing": False, "overlay_id": overlay_id, **identity,
              "control_six_model_receipt_sha256": digest(args.six_receipt), "control_six_capture_sha256": sha(six_bytes),
              "control_model_preparation_sha256": six["candidate_preparation_sha256"], "ffmpeg_sha256": digest(ffmpeg),
              "source_prefix_hex": CONTROL_PREFIX.hex(), "candidate_prefix_hex": CANDIDATE_PREFIX.hex(),
              "prefix_bytes": len(CANDIDATE_PREFIX), "harness_sha256": sha(bench.read_bytes()), "clips": clips,
              "synthetic_packet_cap": cap}
    (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
