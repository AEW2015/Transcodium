#!/usr/bin/env python3
"""Replay six original ProRes LT packets through the P1 q120 native board model."""

import argparse
import json
from pathlib import Path
import re
from runpy import run_path

from stage_p1_stripe import AV1, DECKS, MODE, QSF, REPLAY, replace, sha


ORIGINAL = json.loads((REPLAY / "board.json").read_text())
STRIPE = json.loads((MODE / "stripe_packet/camera-stripe-packet-result.json").read_text())
BOARD = run_path(str(REPLAY / "board_top.py"))
DECODERS = ("libaom-av1", "libdav1d")
DECODED_SHA = "ec099b1478f11b6e5f787d2e4ee0111dca682d24bb0ff59a8e5bfb1e3438c9fc"


def split_oracle(oracle_path, output):
    stream = oracle_path.read_bytes()
    if sha(stream) != STRIPE["matched_packet_stream_sha256"]:
        raise ValueError("the q120 oracle differs from the exact camera stripe replay")
    obu = run_path(str(AV1 / "scan/replay_lossy_range.py"))["obus"]
    parts = []
    packet = bytearray()
    for kind, header, payload in obu(stream):
        expected_kind = (2, 1, 6)[len(parts) % 3]
        if kind != expected_kind:
            raise ValueError("expected one temporal delimiter, sequence and frame OBU per packet")
        parts.append(kind)
        packet.extend(header + payload)
        if kind == 6:
            frame = len(parts) // 3 - 1
            match = STRIPE["frames"][frame]
            if sha(packet) != match["packet_sha256"] or len(packet) != match["packet_bytes"]:
                raise ValueError("q120 packet differs from the sealed oracle hash or extent")
            (output / f"frame-{frame}.obu").write_bytes(packet)
            packet.clear()
    if packet or len(parts) != 18:
        raise ValueError("expected six complete camera packets")


def model_sources(project):
    for kind, value in BOARD["HELPER"]["compile_rows"](project / QSF):
        if kind == "VERILOG_MACRO":
            yield "-D" + value
        elif kind == "SEARCH_PATH":
            yield "-I" + str((project / value).resolve(strict=True))
        else:
            yield str((project / value).resolve(strict=True))


def native_proof(project):
    verify = run_path(str(REPLAY / "audit_timing.py"))["verify_sources"]
    base = verify(project, "p1")
    original = ORIGINAL["routes"]["p1"]
    bench = BOARD["checked"](BOARD["P1_BENCH"], original["source_testbench_sha256"])
    testbench = replace(bench.read_text(), "COUNT = 24,", "COUNT = 6,")
    testbench = replace(testbench, "result.keyframe != (seq % 3 == 0)", "!result.keyframe")
    proof = {"scope": "Six distinct original Blackmagic ProRes LT packets through the P1 q120 native board model",
             "route": "p1", "frames": 6, "distinct_source_pictures": 6, "physical_hardware": False,
             "source_clip_sha256": ORIGINAL["source_clip_sha256"],
             "submitted_packet_sha256": [row["sha256"] for row in ORIGINAL["source_packets"]],
             "capture_sha256": STRIPE["matched_packet_stream_sha256"],
             "model_testbench_sha256": sha(testbench.encode()),
             "candidate_preparation_sha256": sha((project / "preparation.json").read_bytes()),
             "expected_hd_nv12_sha256": STRIPE["source_nv12_prefix_sha256"], "base_id": base,
             "stock_decoder_i420_sha256": dict.fromkeys(DECODERS, DECODED_SHA)}
    packets = [{"bytes": row["packet_bytes"], "sha256": row["packet_sha256"]} for row in STRIPE["frames"]]
    return {**original, "proof": proof, "encoded_oracles": {"frames": packets}}, testbench


def score(proof, trace, capture, ffmpeg, dec265, *, packet_sizes=None):
    BOARD["checked"](capture, proof["capture_sha256"])
    count = proof["frames"]
    log = trace.read_text()
    origin, = re.findall(r"^PRORES_DUPLEX_RELEASE_START ns=(\d+)$", log, re.M)
    completions = re.findall(r"^PRORES_DUPLEX_NATIVE_EXACT sequence=(\d+) bytes=(\d+) ns=(\d+)$", log, re.M)
    phases = re.findall(r"^PRORES_PHASE (\S+) slot=(\d+) ns=(\d+)$", log, re.M)
    if packet_sizes is None:
        packet_sizes = [row["packet_bytes"] for row in STRIPE["frames"]]
    if ([int(index) for index, _, _ in completions] != list(range(count)) or
            [int(size) for _, size, _ in completions] != packet_sizes or
            f"HAWKEYE_PRORES_NATIVE_DUPLEX_EXACT frames={count} " not in log):
        raise ValueError(f"the P1 model failed to retire all {count} original pictures in order")
    points = [[int(origin) + i * BOARD["PERIOD_NS"], int(stamp)] for i, (_, _, stamp) in enumerate(completions)]
    latency = [completion - release for release, completion in points]
    if any(value < 0 for value in latency) or any(a[1] >= b[1] for a, b in zip(points, points[1:])):
        raise ValueError("invalid modeled release or completion timestamp")
    starts = [(int(slot), int(stamp)) for kind, slot, stamp in phases if kind == "surface_read_started"]
    fences = [(int(slot), int(stamp)) for kind, slot, stamp in phases if kind == "pixels_retired"]
    if (len(starts) != count or len(fences) != count or
            any(slot != fence_slot or start >= fence for (slot, start), (fence_slot, fence) in zip(starts, fences))):
        raise ValueError("native stripe reads and tagged surface fences differ")
    BOARD["check_decoders"](capture, "obu", proof["stock_decoder_i420_sha256"], ffmpeg, dec265)
    fps = (count - 1) * 1e9 / (points[-1][1] - points[0][1])
    return {**proof, "captured_packet_bytes": capture.stat().st_size, "fps_first_to_last": fps,
            "real_time_30fps_model_pass": fps > 30, "misses_50ms": sum(value > 50_000_000 for value in latency),
            "worst_release_to_host_ns": max(latency), "release_and_completion_times_ns": points,
            "native_first_read_and_tagged_fence_ns": [[slot, start, fence] for (slot, start), (_, fence) in zip(starts, fences)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("candidate", "packets", "camera_obu", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--lint", action="store_true")
    args = parser.parse_args()
    args.project = args.candidate / DECKS[1]
    args.oracle = args.output / "oracle"
    args.oracle.mkdir(parents=True, mode=0o700)
    split_oracle(args.camera_obu, args.oracle)
    route, testbench = native_proof(args.project)
    proof = route["proof"]
    fixture, header = BOARD["stage"](ORIGINAL, route, args.packets, args.oracle, args.output)
    (args.output / "fixed_hevc_fixture.svh").write_text(header)
    bench = args.output / "board_tb.sv"
    bench.write_text(testbench)
    helper = BOARD["HELPER"]
    tool = helper["resolve_tool"](args.verilator)
    obj = args.output / "obj"
    mode = ["--lint-only"] if args.lint else ["--binary", "-j", str(args.jobs), "--Mdir", obj,
                                             "--output-split", "10000", "-CFLAGS", "-O2"]
    common = BOARD["COMMON"] / "rtl"
    command = [tool, *mode, "--timing", "--assert", "-Wno-fatal", "--top-module", "hawkeye_pio_replay_tb",
               f"-I{args.output}", *model_sources(args.project), common / "ip_model.sv", common / "memory.sv",
               common / "arria10_pr_avmm_bfm.sv", bench]
    helper["run_logged"](command, args.project, args.output / "build.log", helper["verilator_environment"](tool))
    if not args.lint:
        capture, trace = args.output / "capture.obu", args.output / "replay.log"
        helper["run_logged"]([obj / "Vhawkeye_pio_replay_tb", f"+fixture={fixture}", f"+capture={capture}",
                              "+pace-ns=31250000", "+timeout-ns=420000000"], args.project, trace)
        result = score(proof, trace, capture, args.ffmpeg, None)
        (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(args.output / ("build.log" if args.lint else "result.json"))


if __name__ == "__main__":
    main()
