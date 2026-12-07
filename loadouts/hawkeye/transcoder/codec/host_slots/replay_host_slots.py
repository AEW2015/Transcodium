#!/usr/bin/env python3
"""Run the four-worker ProRes lane behind its two-slot host admission seam."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BUILD = REPO / "build"
FFMPEG = REPO.parent / "pcie_dp_ddr_overlay_a5_es/capture/tools/ffmpeg"
TRANSCODER = REPO / "transcoder"
R4 = BUILD / "hawkeye-codec/prores-1080-host-slots-w4-r4"
R4_RECEIPT = "30b437b31285a38b2f964a270b43817df589042f0bd904d22c461ed710305f5e"
R4_MANIFEST = "cf25bb6e604affdd2121fbee2392f676da4e281b2e58b025c2198073b4f1c266"
sys.path.append(str(HERE.parent / "joined"))
from replay_prores_pcm import codec_model_clock, digest, replace, replace_region


def driver(source):
    experiment = (HERE / "host_slot_trial.inc").read_text()
    source = replace_region(source, "    void invalid_address(", "    Vprores_lane_sim dut;", experiment + "\n\n")
    source = replace_region(source, "    void submit(", "    template<typename Predicate>", "")
    source = replace(source, "        dut.reset = 1;\n        for (unsigned tick",
                     "        dut.reset = 0;\n        dut.eval();\n        dut.reset = 1;\n        dut.eval();\n        for (unsigned tick")
    source = replace(source, "        if (aw && w) {", "        const auto writes_before = write_beats;\n        if (aw && w) {")
    source = replace(source, "        dut.memory_clk = 1;", "        if (write_beats == writes_before) host_memory_edge();\n        dut.memory_clk = 1;")
    source = replace_region(source, "    Test simulation;", '    std::cout << "CODEC_PERSONA_LANE: PASS',
                            "    Test simulation;\n"
                            "    simulation.pace(frames, capture, std::stoul(argv[4]), "
                            "std::stoul(argv[5]), std::stoul(argv[6]), std::stoul(argv[7]));\n")
    source = replace(source, 'check(argc == 4, "usage: Vprores_lane_sim cases.txt expected.obu capture.obu")',
                     'check(argc == 8, "usage: Vprores_lane_sim cases.txt expected.obu capture.obu repeats fps h2d_cycles lease_ms")')
    return codec_model_clock(source, 8000)


def build(out):
    previous = R4 / "result.json"
    if digest(previous) != R4_RECEIPT or digest(R4 / "stage-sources.json") != R4_MANIFEST:
        raise ValueError("The frozen two-slot r4 integration evidence changed")
    original = json.loads(previous.read_text())
    snapshots = out / "sources"
    snapshots.mkdir()
    sources = []
    for name, checksum in original["sources"].items():
        path = Path(name)
        if digest(path) != checksum:
            raise ValueError(f"Frozen r4 input changed: {path}")
        if path.suffix == ".cpp":
            continue
        copy = snapshots / path.name
        copy.write_bytes(path.read_bytes())
        sources.append(copy)
    harness = snapshots / "prores_lane_sim.cpp"
    harness.write_text(driver((TRANSCODER / "av1/prores_lane_sim.cpp").read_text()))
    sources.append(harness)
    command = original["build"][:original["build"].index("--top-module") + 1]
    command += ["prores_lane_sim", *map(str, sources)]
    command[command.index("--Mdir") + 1] = str(out / "obj")
    command[command.index("-j") + 1] = "1"
    tool = Path(command[0])
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("w") as log:
        subprocess.run(command, check=True, env=env, stdout=log, stderr=subprocess.STDOUT)
    return command, {str(path): digest(path) for path in sources}


def decoder_hash(av1, name, output):
    subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", name,
                    "-i", str(av1), "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", str(output)], check=True)
    return digest(output)


def write_stage_manifest(out, receipt):
    sources = {path: checksum for path, checksum in receipt["sources"].items()
               if Path(path).suffix in {".sv", ".v"} and Path(path).name != "prores_lane_sim.sv"}
    for path, checksum in sources.items():
        if digest(Path(path)) != checksum:
            raise ValueError(f"Verified host-slot source changed: {path}")
    manifest = {"top_module": "prores_host_slot_lane", "sources": sources,
                "slot_stride": 0x400000, "input_slot_bytes": 0x3fff80,
                "output_offsets": [0xb40000, 0xf40000], "output_slot_bytes": 65536,
                "verified_replay_sha256": digest(out / "result.json")}
    (out / "stage-sources.json").write_text(json.dumps(manifest, indent=2) + "\n")


def fixtures(label):
    if label == "held-out":
        base = BUILD / "hawkeye-integration/four-workers-held-out-125"
        anchor = base / "result.json"
        receipt = json.loads(anchor.read_text())
        pins = {Path(name): checksum for name, checksum in receipt["input_fixtures_sha256"].items()}
        cases = next(path for path in pins if path.name == "cases.txt")
        oracle = base / "capture.obu"
    else:
        base = BUILD / "hawkeye-codec/detail-full"
        anchor = BUILD / "hawkeye-integration/four-workers-detail-125/result.json"
        receipt = json.loads(anchor.read_text())
        manifest = base / "reference/manifest.json"
        compressed = base / "reference/input.prores"
        scaled = base / "scaled.nv12"
        cases = base / "cases.txt"
        oracle = base / "av1-reference/hardware.obu"
        pins = {
            manifest: "f6a42486e5e4f85f1128594981302dc84e6a20e34bed7002eee7ca2eee788b2b",
            compressed: "dd1a25fb0b6a184790b8a29792622b6ef945951e60752e0e02cf67bf90b76ad8",
            scaled: receipt["scaled_nv12_sha256"],
            cases: receipt["case_table_sha256"],
        }
        packet_table = json.loads(manifest.read_text())["packets"]
        for index, (line, packet) in enumerate(zip(cases.read_text().splitlines(), packet_table, strict=True)):
            _, source, offset, length, surface, position, _ = line.split()
            if (Path(source) != compressed or Path(surface) != scaled or int(offset) != packet["offset"]
                    or int(length) != packet["bytes"] or int(position) != index * 3_110_400):
                raise ValueError("The high-detail case table differs from its packet/surface manifest")
    pins[oracle] = receipt["capture"]["sha256"]
    for path, expected in pins.items():
        if digest(path) != expected:
            raise ValueError(f"Pinned {label} input changed: {path}")
    rows = [line.split() for line in cases.read_text().splitlines()]
    largest = max(int(row[3]) for row in rows)
    if len(rows) != 6 or largest > 0x3fff80:
        raise ValueError("The fixture does not fit the six-picture two-slot replay")
    pins[anchor] = digest(anchor)
    return cases, oracle, receipt["capture"]["decoders"], pins, largest


def peak_between(frames, entered, exited):
    changes = defaultdict(int)
    for frame in frames:
        changes[frame[entered]] += 1
        changes[frame[exited]] -= 1
    peak = current = 0
    for cycle in sorted(changes):
        current += changes[cycle]
        peak = max(peak, current)
    if current:
        raise ValueError("Unbalanced event timeline")
    return peak


def replay_fixture(label, fixture, out, model, args, command, sources):
    cases, oracle, decoder_oracles, pins, largest = fixture
    out.mkdir()
    capture = out / "capture.obu"
    replay = [str(model), str(cases), str(oracle), str(capture), str(args.repeat), str(args.fps),
              str(args.h2d_beat_cycles), str(args.output_lease_ms)]
    trace = out / "replay.log"
    with trace.open("w") as log:
        subprocess.run(replay, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=1200)
    if capture.read_bytes() != oracle.read_bytes() * args.repeat:
        raise ValueError(f"The host-slot stream changed the {label} AV1 bytes")
    reconstruction = {}
    for decoder, expected in decoder_oracles.items():
        raw = out / f"{decoder}-reference.i420"
        if decoder_hash(oracle, decoder, raw) != expected:
            raise ValueError(f"The four-worker reference reconstruction changed in {decoder}")
        reconstructed = decoder_hash(capture, decoder, out / f"{decoder}.i420")
        if reconstructed != sha256(raw.read_bytes() * args.repeat).hexdigest():
            raise ValueError(f"The host-slot reconstruction changed in {decoder}")
        reconstruction[decoder] = reconstructed
    lines = trace.read_text().splitlines()
    frames = [{key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)} for line in lines if line.startswith("picture=")]
    summary = next(line for line in lines if line.startswith("HOST_SLOT_PASS"))
    if len(frames) != args.repeat * 6:
        raise ValueError("Incomplete host-slot accounting")
    period = 125_000_000 // args.fps
    gaps = [right["fetched"] - left["fetched"] for left, right in zip(frames, frames[1:])]
    latencies = [row["fetched"] - row["arrival"] for row in frames]
    if any(row["arrival"] != frames[0]["arrival"] + index * period
           or not (row["upload_start"] < row["upload_fence"] <= row["admitted"] <= row["issued"]
                   <= row["fenced"] <= row["fetched"])
           for index, row in enumerate(frames)):
        raise ValueError("Missing or out-of-order host and codec events")
    receipt = {"scope": "Four-worker 1080p ProRes to AV1, guarded two-slot host seam, bounded DDR model",
               "fixture": label, "pictures": len(frames), "fixture_sha256": {str(p): h for p, h in pins.items()},
               "max_input_bytes": largest, "codec_mhz": 125, "ddr_mhz": 200,
               "ddr_read_delay_ns": 300, "ddr_write_response_ns": 80,
               "paced_fps": args.fps, "pace_period_ms": 1000 / args.fps, "deadline_ms": 50,
               "tag_pts_step_90khz": 3000 if args.fps == 32 else 2250,
               "host_prefetch_ms": [2, 16], "modeled_output_lease_hold_ms": args.output_lease_ms,
               "h2d_model": "one eligible 32-byte beat when unused by codec writes and 80 ns final fence",
               "h2d_beat_period_ddr_cycles": args.h2d_beat_cycles,
               "h2d_peak_mb_s": 32 * 200 / args.h2d_beat_cycles,
               "max_h2d_upload_ms": max(row["upload_fence"] - row["upload_start"] for row in frames) / 125_000,
               "d2h_model": "immediate checked fetch at completion pop, followed by a held lease",
               "deadline_misses": sum(value > 6_250_000 for value in latencies),
               "latencies_over_pace_period": sum(value > period for value in latencies),
               "fetch_intervals_over_pace_period": sum(value > period for value in gaps),
               "max_pts_to_fetch_ms": max(latencies) / 125_000,
               "max_arrival_to_admit_ms": max(row["admitted"] - row["arrival"] for row in frames) / 125_000,
               "max_issue_to_fence_ms": max(row["fenced"] - row["issued"] for row in frames) / 125_000,
               "max_fence_to_fetch_ms": max(row["fetched"] - row["fenced"] for row in frames) / 125_000,
               "first_arrival_to_fetch_ms": latencies[0] / 125_000,
               "last_arrival_to_fetch_ms": latencies[-1] / 125_000,
               "max_output_gap_ms": max(gaps) / 125_000,
               "first_to_last_output_fps": 125_000_000 * len(gaps) / sum(gaps),
               "peak_due_unadmitted": peak_between(frames, "arrival", "admitted"),
               "peak_due_unfetched": peak_between(frames, "arrival", "fetched"),
               "peak_admitted_unfetched": peak_between(frames, "admitted", "fetched"),
               "peak_fenced_unfetched": peak_between(frames, "fenced", "fetched"),
               "frames": frames, "summary": summary, "capture_sha256": digest(capture), "decoders": reconstruction,
               "build": command, "replay": replay, "sources": sources, "r4_stage_manifest_sha256": R4_MANIFEST}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    write_stage_manifest(out, receipt)
    print(out / "result.json", flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--repeat", type=int, choices=(2, 4), default=2)
    cli.add_argument("--fps", type=int, choices=(32, 40), default=32)
    cli.add_argument("--fixture", choices=("held-out", "high-detail", "both"), default="held-out")
    cli.add_argument("--h2d-beat-cycles", type=int, choices=(4, 52), default=4)
    cli.add_argument("--output-lease-ms", type=int, choices=(5, 25), default=25)
    args = cli.parse_args()
    out = args.output.resolve()
    labels = ("held-out", "high-detail") if args.fixture == "both" else (args.fixture,)
    selected = {label: fixtures(label) for label in labels}
    out.mkdir(parents=True)
    command, sources = build(out)
    model = out / "obj/Vprores_lane_sim"
    for label in labels:
        replay_fixture(label, selected[label], out / label, model, args, command, sources)


if __name__ == "__main__":
    main()
