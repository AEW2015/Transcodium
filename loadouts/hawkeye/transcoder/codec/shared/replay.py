#!/usr/bin/env python3
"""Replay concurrent compressed ProRes packets through one banked AV1 encoder."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

from stage_sources import stage, stage_four_workers
from replay_av1_context import check_decode
from replay_prores import digest, save_json


FIELDS = ("stream", "sequence", "arrival_cycle", "admission_cycle", "reader_start_cycle", "encoder_grant_cycle",
          "publication_cycle", "completion_cycle", "output_bytes", "read_beats", "write_beats")
PICTURE_BYTES = 1920 * 1080 * 3 // 2


def fixtures(donor, context, case, ffmpeg, out, detail_b):
    ref = runpy.run_path(str(donor / "work/prores/dual-packet-slot-next/replay.py"))
    selected = []
    for label in ("original", "held-out"):
        archive, stream, pins = ref["INPUTS"][label]
        if any(digest(path) != want for path, want in pins.items()):
            raise ValueError(f"The pinned compressed or scaled fixture changed: {label}")
        selected.append((archive / "cases.txt", stream))
    raw_a = (context / "A-isolated/reconstruction.i420").read_bytes()
    raw_b = (context / "B-isolated/reconstruction.i420").read_bytes()
    if any(digest(entry[1]) != digest(context / f"{label}-isolated/hardware.obu")
           for label, entry in zip(("A", "B"), selected, strict=True)):
        raise ValueError("The banked encoder oracles differ from the pinned full ProRes replay")
    if case == "reset":
        b_cases, b_stream = selected[1]
        rows = [line.split() for line in b_cases.read_text().splitlines()]
        b_first_two_bytes = sum(int(line[-1]) for line in rows[:2])
        after = context / "B-reset-isolated"
        lengths = json.loads((after / "result.json").read_text())["frame_id_bytes_cycles_to_last_cycles_to_first"]
        for row, values in zip(rows[2:], lengths, strict=True):
            row[-1] = str(values[1])
        staged_cases = out / "B-reset-cases.txt"
        staged_cases.write_text("".join(" ".join(line) + "\n" for line in rows))
        staged_stream = out / "B-reset-expected.obu"
        staged_stream.write_bytes(b_stream.read_bytes()[:b_first_two_bytes] + (after / "hardware.obu").read_bytes())
        raw_b = raw_b[:2 * PICTURE_BYTES] + (after / "reconstruction.i420").read_bytes()
        selected[1] = (staged_cases, staged_stream)
    elif case == "drop":
        b_cases, _ = selected[1]
        source = (context / "stream-B.i420").read_bytes()
        surviving = out / "B-without-picture-2.i420"
        surviving.write_bytes(source[:2 * PICTURE_BYTES] + source[3 * PICTURE_BYTES:])
        oracle = out / "B-drop-isolated"
        verilator = json.loads((context / "result.json").read_text())["commands"][0][0]
        command = [sys.executable, "-B", donor / "sim/av1/verify_dc_gop1080.py", oracle,
                   "--fixture", "raw", "--input", surviving, "--verilator", verilator, "--ffmpeg", ffmpeg]
        with (out / "B-drop-isolated.log").open("wb") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=900)
        save_json(out / "B-drop-command.json", list(map(str, command)))
        lengths = json.loads((oracle / "result.json").read_text())["frame_id_bytes_cycles_to_last_cycles_to_first"]
        expected_sizes = [row[1] for row in lengths]
        expected_sizes.insert(2, 0)
        rows = [line.split() for line in b_cases.read_text().splitlines()]
        for row, length in zip(rows, expected_sizes, strict=True):
            row[-1] = str(length)
        staged_cases = out / "B-drop-cases.txt"
        staged_cases.write_text("".join(" ".join(line) + "\n" for line in rows))
        selected[1] = (staged_cases, oracle / "hardware.obu")
        raw_b = (oracle / "reconstruction.i420").read_bytes()
    if detail_b:
        summary = json.loads((detail_b / "result.json").read_text())
        av1 = detail_b / "av1-reference/hardware.obu"
        scaled = detail_b / "scaled.nv12"
        raw = detail_b / "av1-reference/reconstruction.i420"
        manifest = json.loads((detail_b / "reference/manifest.json").read_text())
        inputs = ((av1, summary["av1_sha256"]), (scaled, summary["scaled_nv12_sha256"]),
                  (raw, summary["av1_reconstruction_sha256"]),
                  (detail_b / "reference/input.prores", manifest["sha256"]["input.prores"]))
        if any(digest(path) != expected for path, expected in inputs):
            raise ValueError("The high-detail compressed, scaled or AV1 oracle fixture changed")
        cases = detail_b / "cases.txt"
        for index, (line, packet) in enumerate(zip(cases.read_text().splitlines(), manifest["packets"], strict=True)):
            _, source, offset, length, nv12, position, _ = line.split()
            if (Path(source) != detail_b / "reference/input.prores" or Path(nv12) != scaled
                    or int(offset) != packet["offset"] or int(length) != packet["bytes"]
                    or int(position) != index * PICTURE_BYTES):
                raise ValueError("The high-detail case table does not match its packet and surface manifest")
        selected[1] = (cases, av1)
        raw_b = raw.read_bytes()
    return selected, (raw_a, raw_b)


def repeat_fixture(fixture, label, count, out):
    cases, oracle = fixture
    rows = cases.read_text().splitlines(keepends=True)
    if len(rows) != 6 or not rows[-1].endswith("\n"):
        raise ValueError("The repeated replay needs a complete six-row case table")
    repeat_cases = out / f"{label}-repeated-cases.txt"
    repeat_oracle = out / f"{label}-repeated-expected.obu"
    repeat_cases.write_text("".join(rows * count))
    repeat_oracle.write_bytes(oracle.read_bytes() * count)
    return repeat_cases, repeat_oracle


def replay(case, binary, donor, context, ffmpeg, out, fps, stagger, playout, detail_b, period_ps, architecture, repeat):
    out.mkdir()
    fixtures_in, recon = fixtures(donor, context, case, ffmpeg, out, detail_b)
    if repeat > 1:
        fixtures_in = [repeat_fixture(fixture, label, repeat, out)
                       for fixture, label in zip(fixtures_in, ("A", "B"), strict=True)]
        recon = tuple(raw * repeat for raw in recon)
    captures = tuple(out / f"{label}.obu" for label in ("A", "B"))
    command = [binary]
    for (table, oracle), capture in zip(fixtures_in, captures, strict=True):
        command.extend((table, oracle, capture))
    codec_hz = 1e12 / period_ps
    clocks_per_ms = codec_hz / 1000
    period = round(codec_hz / fps) if fps else 0
    command.extend((case, str(period), "staggered" if stagger else "simultaneous", str(period_ps)))
    trace = out / "trace.tsv"
    with trace.open("wb") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=max(1800, 450 * repeat))
    for capture, (_, oracle) in zip(captures, fixtures_in, strict=True):
        if digest(capture) != digest(oracle):
            raise ValueError(f"Fenced AV1 bytes differ for {case}/{capture.stem}")
    rows = [line.split("\t") for line in trace.read_text().splitlines()]
    frames = [dict(zip(FIELDS, map(int, row[1:]), strict=True)) for row in rows if row[0] == "frame"]
    native_emif = architecture.get("native_emif", False)
    for lane in range(2):
        expected = [0, 1, 3, 4, 5] if lane == 1 and case == "drop" else list(range(6 * repeat))
        if [f["sequence"] for f in frames if f["stream"] == lane] != expected:
            raise ValueError(f"Stream {lane} omitted, duplicated or reordered pictures")
    for frame in frames:
        frame["source_pts"] = 1000 * frame["sequence"]
    stage_events = {}
    for label in ("last_pixel", "last_byte"):
        transfers = [row for row in rows if row[0] == label]
        by_picture = {(int(row[1]), int(row[2])): int(row[3]) for row in transfers}
        if len(by_picture) != len(transfers):
            raise ValueError(f"The shared encoder emitted duplicate {label} markers")
        stage_events[label] = by_picture
    stage_trace = any(stage_events.values())
    if stage_trace:
        for frame in frames:
            tag = (frame["stream"], frame["sequence"])
            frame["last_pixel_cycle"] = stage_events["last_pixel"][tag]
            frame["last_byte_cycle"] = stage_events["last_byte"][tag]
            if not (frame["encoder_grant_cycle"] <= frame["last_pixel_cycle"] <= frame["last_byte_cycle"]
                    <= frame["publication_cycle"]):
                raise ValueError("Encoder transfer markers escaped their picture ownership interval")
    if native_emif:
        decode_rows = [row for row in rows if row[0] == "decode"]
        decode_starts = {(int(row[1]), int(row[2])): int(row[3]) for row in decode_rows}
        transactions = len(frames) + (case == "drop")
        if len(decode_starts) != transactions or len(decode_rows) != transactions:
            raise ValueError("Native replay omitted or duplicated a ProRes decode start")
        for frame in frames:
            frame["decode_start_cycle"] = decode_starts[(frame["stream"], frame["sequence"])]
            if not frame["admission_cycle"] <= frame["decode_start_cycle"] <= frame["reader_start_cycle"]:
                raise ValueError("The native ProRes decoder start escaped input and HD reader ordering")
    start = min(f["arrival_cycle"] for f in frames)
    end = max(f["completion_cycle"] for f in frames)
    first_complete = min(f["completion_cycle"] for f in frames)
    deadline_cycles = round(playout * clocks_per_ms)
    per_stream = {}
    for index, name in enumerate(("A", "B")):
        lane = [f for f in frames if f["stream"] == index]
        per_stream[name] = {"worst_latency_ms": max(f["completion_cycle"] - f["arrival_cycle"] for f in lane) / clocks_per_ms,
                            "worst_submit_to_hd_reader_ms": max(f["reader_start_cycle"] - f["admission_cycle"] for f in lane) / clocks_per_ms,
                            "worst_hd_reader_to_encoder_grant_ms": max(0, max(f["encoder_grant_cycle"] - f["reader_start_cycle"]
                                                                              for f in lane)) / clocks_per_ms,
                            "worst_grant_to_publication_ms": max(f["publication_cycle"] - f["encoder_grant_cycle"] for f in lane) / clocks_per_ms,
                            "worst_completion_gap_ms": max(b["completion_cycle"] - a["completion_cycle"]
                                                           for a, b in zip(lane, lane[1:])) / clocks_per_ms}
        if native_emif:
            per_stream[name]["worst_decode_start_to_hd_reader_ms"] = max(
                frame["reader_start_cycle"] - frame["decode_start_cycle"] for frame in lane) / clocks_per_ms
        if stage_trace:
            stages = (("grant_to_last_pixel", "encoder_grant_cycle", "last_pixel_cycle"),
                      ("last_pixel_to_last_byte", "last_pixel_cycle", "last_byte_cycle"),
                      ("last_byte_to_publication", "last_byte_cycle", "publication_cycle"))
            per_stream[name].update({f"worst_{label}_ms": max(f[end] - f[start] for f in lane) / clocks_per_ms
                                     for label, start, end in stages})
        if period:
            late = [max(0, f["completion_cycle"] - f["arrival_cycle"] - deadline_cycles) for f in lane]
            backlog = [sum(f["arrival_cycle"] <= tick < f["completion_cycle"] for f in lane)
                       for tick in (f["arrival_cycle"] for f in lane)]
            for f, excess, queued in zip(lane, late, backlog, strict=True):
                f["deadline_cycle"] = f["arrival_cycle"] + deadline_cycles
                f["lateness_ms"] = excess / clocks_per_ms
                f["backlog_at_arrival"] = queued
            per_stream[name].update(late_pictures=sum(excess > 0 for excess in late),
                                    worst_lateness_ms=max(late) / clocks_per_ms, peak_backlog=max(backlog))
    memory = ({"modeled_write_visibility_delay_ns": 80,
               "native_bank_counters": [
                   dict(zip(("stream", "width_bits", "read_beats_including_write_readbacks", "write_beats",
                             "maximum_command_stall_cycles", "peak_read_queue", "peak_write_queue"),
                            map(int, row[1:]), strict=True)) for row in rows if row[0] == "native_ddr"]}
              if native_emif else
              {"modeled_write_response_delay_ns": 80,
               "longest_eligible_ddr_waits_ns": [{"stream": int(row[1]), "axi_id": int(row[2]),
                                                  "read_address": 5 * int(row[3]), "read_response": 5 * int(row[4]),
                                                  "write_address": 5 * int(row[5])}
                                                 for row in rows if row[0] == "ddr"]})
    return {"commands": list(map(str, command)), "scope": "shared encoder via independent compressed/HD/AV1 DDR windows",
            "architecture": architecture,
            "clocks_mhz": {"codec": codec_hz / 1e6, "memory": 200}, "codec_period_ps": period_ps,
            "modeled_read_delay_ns": 300, "source_time_base": "1/30000", **memory,
            "frames": frames, "per_stream": per_stream,
            "reset_and_rejected_events": [row for row in rows if row[0] in ("reset", "rejected", "native_write_corruption")],
            "slot_ownership_checks": [row for row in rows if row[0] == "overlap"],
            "aggregate_completions_per_second_including_startup": codec_hz * len(frames) / (end - start),
            "aggregate_inter_completion_pictures_per_second": codec_hz * (len(frames) - 1) / (end - first_complete),
            "rate_per_stream": fps, "playout_offset_ms": playout if fps else None, "staggered_arrivals": stagger,
            "six_picture_cohort_repetitions": repeat,
            "fixture_paths": [str(table) for table, _ in fixtures_in],
            "capture_sha256": {file.stem: digest(file) for file in captures},
            "decoders_sha256": {file.stem: check_decode(ffmpeg, file, pixels, out / file.stem)
                                for file, pixels in zip(captures, recon, strict=True)}}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--base", type=Path, required=True)
    cli.add_argument("--donor", type=Path, required=True)
    cli.add_argument("--context", type=Path, required=True)
    cli.add_argument("--ffmpeg", type=Path, required=True)
    cli.add_argument("--mode", choices=("both", "normal", "reset", "drop"), default="both")
    cli.add_argument("--fps", type=int, choices=(30, 40), help="Pace both streams against a fixed deadline")
    cli.add_argument("--stagger", action="store_true", help="Delay B source arrivals by half of one frame")
    cli.add_argument("--playout-ms", type=float, default=66.667)
    cli.add_argument("--period-ps", type=int, choices=(7692, 8000, 10000), default=10000)
    cli.add_argument("--reuse-model", type=Path, help="Replay a previously built shared model")
    cli.add_argument("--two-slots", action="store_true", help="Allow the next picture to enter a different slot")
    cli.add_argument("--detail-b", type=Path, help="Use the verified high-detail ProRes fixture as stream B")
    cli.add_argument("--four-worker-base", type=Path, help="Use the sealed four-worker decoder only for stream B")
    cli.add_argument("--repeat", type=int, choices=range(1, 9), default=1,
                     help="Repeat each six-picture cohort without resetting hardware")
    cli.add_argument("--native-wrapper", type=Path,
                     help="Use the shell's two-bank native EMIF wrapper from replay_shared_emif.py")
    cli.add_argument("--wide-memory-reader", action="store_true",
                     help="Accept four native HD pixels into the FIFO on each memory beat")
    job = cli.parse_args()
    if job.mode == "drop" and not job.two_slots:
        cli.error("--mode drop requires --two-slots")
    if job.detail_b and job.mode != "normal":
        cli.error("The high-detail B fixture currently uses --mode normal")
    if job.four_worker_base and not job.two_slots:
        cli.error("The asymmetric decoder experiment requires --two-slots")
    if job.repeat > 1 and (not job.two_slots or job.mode != "normal"):
        cli.error("Extended replays require --two-slots and --mode normal")
    if job.native_wrapper and (not job.two_slots or job.mode not in ("normal", "drop")):
        cli.error("Native wrapper testing requires --two-slots and one explicit test mode")
    out, base, donor, context, ffmpeg = (p.resolve() for p in (job.out, job.base, job.donor, job.context, job.ffmpeg))
    here = Path(__file__).resolve().parent
    repo = here.parents[2]
    if job.reuse_model:
        previous = job.reuse_model.resolve()
        out.mkdir(parents=True)
        receipt = json.loads((previous / "build-inputs.json").read_text())
        if any(digest(Path(path)) != value for path, value in receipt["sources_sha256"].items()):
            raise ValueError("The previous shared replay sources changed")
        if job.two_slots != ("-DHAWKEYE_TWO_SLOTS" in receipt["command"]):
            raise ValueError("The previous simulator has a different slot configuration")
        if bool(job.native_wrapper) != ("-DHAWKEYE_NATIVE_EMIF" in receipt["command"]):
            raise ValueError("The previous simulator has a different DDR model")
        save_json(out / "build-inputs.json", receipt)
        architecture = receipt.get("architecture", {"slots_per_stream": 2 if job.two_slots else 1,
                                   "asymmetric_decoder": "-DHAWKEYE_ASYMMETRIC_DECODE" in receipt["command"]})
        if job.native_wrapper and "native_wrapper_sha256" in architecture and (
                digest(job.native_wrapper) != architecture["native_wrapper_sha256"]):
            raise ValueError("The requested native wrapper differs from the previously built wrapper")
        if job.wide_memory_reader != architecture.get("wide_memory_reader", False):
            raise ValueError("The previous simulator has a different HD memory reader width")
        command = receipt["command"]
        object_directory = Path(command[command.index("--Mdir") + 1])
        launch_runs(out, object_directory / "Vprores_shared_sim", donor, context, ffmpeg, job, architecture)
        return
    pinned, donor_sources = stage(base, out, repo, job.wide_memory_reader)
    manifest = pinned["command"]
    prefix = manifest[:manifest.index("--top-module") + 1]
    top = "prores_shared_sim"
    prefix[prefix.index("--Mdir") + 1] = str(out / "obj")
    authored = [repo / "transcoder/hawkeye_frame_pkg.sv", repo / "transcoder/codec_lane_control.sv",
                here / "av1_encoder_link.sv", here / "av1_shared_encoder.sv", here / "prores_two_slot_lane.sv",
                job.native_wrapper.resolve() if job.native_wrapper else here / f"{top}.sv",
                here / "prores_shared_tb.cpp"]
    snapshot = out / "authored"
    snapshot.mkdir()
    local = [Path(shutil.copy2(file, snapshot / file.name)) for file in authored]
    include_files = []
    flags = ["-DHAWKEYE_TWO_SLOTS", "-CFLAGS", "-DHAWKEYE_TWO_SLOTS"] if job.two_slots else []
    if job.native_wrapper:
        flags.extend(("-CFLAGS", "-DHAWKEYE_NATIVE_EMIF"))
        shell = repo / "transcoder/shell"
        bridges = ("hawkeye_emif_bridge.sv", "hawkeye_emif_batch.sv", "hawkeye_emif_read_window.sv",
                   "hawkeye_emif_command_mux.sv")
        local.extend(Path(shutil.copy2(shell / file, snapshot / file)) for file in bridges)
        include_files.append(Path(shutil.copy2(here / "native_memory_edge.inc", snapshot / "native_memory_edge.inc")))
    if job.four_worker_base:
        alternate = stage_four_workers(pinned["built_sources"], job.four_worker_base.resolve(), out,
                                       snapshot / "prores_two_slot_lane.sv", job.wide_memory_reader)
        flags.append("-DHAWKEYE_ASYMMETRIC_DECODE")
        donor_sources += alternate
    command = [*prefix, top, *flags, *map(str, local), *map(str, donor_sources)]
    architecture = {"slots_per_stream": 2 if job.two_slots else 1,
                    "A_decode_build": str(base), "B_decode_build": str(job.four_worker_base.resolve())
                    if job.four_worker_base else str(base), "native_emif": bool(job.native_wrapper),
                    "wide_memory_reader": job.wide_memory_reader}
    if job.native_wrapper:
        architecture["native_wrapper_sha256"] = digest(snapshot / job.native_wrapper.name)
    save_json(out / "build-inputs.json", {"command": command, "architecture": architecture,
              "sources_sha256": {str(path): digest(path) for path in [*local, *donor_sources, *include_files]}})
    exe = Path(command[0])
    env = dict(os.environ)
    env.setdefault("VERILATOR_ROOT", str(exe.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("wb") as build:
        subprocess.run(command, env=env, stdout=build, stderr=subprocess.STDOUT, check=True)
    binary = out / "obj" / f"V{top}"
    launch_runs(out, binary, donor, context, ffmpeg, job, architecture)


def launch_runs(out, binary, donor, context, ffmpeg, job, architecture):
    selected = ("normal", "reset") if job.mode == "both" else (job.mode,)
    with ThreadPoolExecutor(max_workers=len(selected)) as pool:
        runs = {name: pool.submit(replay, name, binary, donor, context, ffmpeg, out / name,
                                  job.fps, job.stagger, job.playout_ms,
                                  job.detail_b.resolve() if job.detail_b else None, job.period_ps, architecture,
                                  job.repeat) for name in selected}
        for name, result in runs.items():
            save_json(out / name / "result.json", result.result())


if __name__ == "__main__":
    main()
