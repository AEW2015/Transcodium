#!/usr/bin/env python3
"""Replay the measured q116 encoder on two ordered, single-worker NV12 slices."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import copyfileobj
import subprocess
import sys

from capture_p1_q118_oracle import camera_packets
from run_stripe_quality import FRAME_BYTES, digest


HERE = Path(__file__).resolve().parent
PICTURES = 300
SPLIT = 150
# The captured model alternates slot addresses and phases DDR jitter modulo five.
PHASE_PERIOD = 10
BOUNDARY_CONTROL_START = SPLIT - PHASE_PERIOD


def run_slice(model, source, output, start, count):
    output.mkdir()
    producer = subprocess.Popen(
        ["dd", f"if={source}", "iflag=skip_bytes,count_bytes", f"skip={start * FRAME_BYTES}",
         f"count={count * FRAME_BYTES}", "bs=1048576", "status=none"],
        stdout=subprocess.PIPE)
    try:
        command = ["/usr/bin/time", "-f", "seconds=%e max_rss_kib=%M", "-o", output / "time.log",
                   "nice", "-n", "10", model, "/dev/stdin", output / "camera.av1.obu", str(count), "38", "4"]
        with (output / "packets.log").open("w") as log:
            replay = subprocess.run(command, stdin=producer.stdout, stdout=log, stderr=log)
    finally:
        producer.stdout.close()
        producer_status = producer.wait()
    replay.check_returncode()
    if producer_status:
        raise RuntimeError(f"the NV12 input slice at picture {start} did not complete")


def replay_pair(model, source, work, slices):
    work.mkdir()
    with ThreadPoolExecutor(max_workers=2) as workers:
        runs = [workers.submit(run_slice, model, source, work / label, start, count)
                for label, start, count in slices]
        for run in runs:
            run.result()


def checked_rows(output, count, profile):
    rows, tiles, pending_tiles = [], [], []
    for line in (output / "packets.log").read_text().splitlines():
        if line.startswith("AV1_TILE_PROFILE "):
            pending_tiles.append(tuple(map(int, line.split()[1:])))
        elif re.fullmatch(r"\d+(?: \d+)*", line):
            row = tuple(map(int, line.split()))
            if len(row) != 20 or row[0] != len(rows) or not 0 < row[1] <= profile["packet_capacity_bytes"]:
                raise ValueError(f"invalid packet index or extent at {output}")
            if (sorted(tile[0] for tile in pending_tiles) != [0, 1] or
                    any(not 0 < tile[2] <= profile["tile_scratch_capacity_bytes"] for tile in pending_tiles)):
                raise ValueError(f"invalid tile scratch extent at {output}")
            rows.append(row)
            tiles.append(pending_tiles)
            pending_tiles = []
        elif line:
            raise ValueError(f"unexpected trace record at {output}: {line}")
    camera = output / "camera.av1.obu"
    if len(rows) != count or pending_tiles or sum(row[1] for row in rows) != camera.stat().st_size:
        raise ValueError(f"incomplete packet retirement at {output}")
    return rows, tiles


def check_boundary(work, profile):
    control, cold = work / "continuous", work / "cold"
    a, a_tiles = checked_rows(control, PHASE_PERIOD + 2, profile)
    b, b_tiles = checked_rows(cold, 2, profile)
    prefix = sum(row[1] for row in a[:PHASE_PERIOD])
    tail = (control / "camera.av1.obu").read_bytes()[prefix:]
    if (tail != (cold / "camera.av1.obu").read_bytes() or
            [row[1:] for row in a[PHASE_PERIOD:]] != [row[1:] for row in b] or a_tiles[PHASE_PERIOD:] != b_tiles):
        raise ValueError("starting at picture 150 changed packets, cycle counters or tile traces")
    return {"continuous_source_pictures": [BOUNDARY_CONTROL_START, SPLIT + 1],
            "cold_source_pictures": [SPLIT, SPLIT + 1], "modeled_address_and_jitter_phase_period": PHASE_PERIOD,
            "matching_packets_sha256": sha256(tail).hexdigest(),
            "matching_stripe_release_cycles": [row[3] for row in b],
            "continuous_process_resources": (control / "time.log").read_text().strip(),
            "cold_process_resources": (cold / "time.log").read_text().strip()}


def merge(work, outputs, profile):
    merged = work / "merged"
    merged.mkdir()
    sizes = []
    peak_tile = [0, 0]
    with (merged / "camera.av1.obu").open("wb") as capture, (merged / "packets.log").open("w") as trace:
        for directory in outputs:
            rows, tiles = checked_rows(directory, SPLIT, profile)
            with (directory / "camera.av1.obu").open("rb") as source:
                copyfileobj(source, capture)
            for row, group in zip(rows, tiles, strict=True):
                for tile in group:
                    peak_tile[tile[0]] = max(peak_tile[tile[0]], tile[2])
                    print("AV1_TILE_PROFILE", *tile, file=trace)
                print(len(sizes), *row[1:], file=trace)
                sizes.append(row[1])
    camera_packets((merged / "camera.av1.obu").read_bytes(), sizes, count=PICTURES)
    return merged, peak_tile


def check_headers(ffmpeg, merged, profile):
    headers = merged / "headers.log"
    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info", "-xerror", "-f", "obu",
               "-i", merged / "camera.av1.obu", "-map", "0:v:0", "-c", "copy",
               "-bsf:v", "trace_headers", "-f", "null", "-"]
    with headers.open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    trace = headers.read_text()
    fields = {"show_existing_frame": "0", "frame_type": "0", "base_q_idx": str(profile["qindex"])}
    for name, expected in fields.items():
        if re.findall(rf"\b{name}\s+\d+\s+=\s+(\d+)", trace) != [expected] * PICTURES:
            raise ValueError(f"the merged AV1 capture has unexpected {name} fields")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "model", "model_receipt", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", type=lambda value: Path(value).absolute(), required=True)
    parser.add_argument("--reuse-boundary", type=lambda value: Path(value).resolve())
    parser.add_argument("--boundary-only", action="store_true")
    args = parser.parse_args()
    profile = json.loads(args.model_receipt.read_text())
    pins = json.loads((HERE / "q116-hard-window-result.json").read_text())
    if (digest(args.model_receipt) != pins["q116_probe_receipt_sha256"] or
            digest(args.model) != pins["q116_saved_model_sha256"] or
            digest(args.source) != profile["source_sha256"] or args.source.stat().st_size != PICTURES * FRAME_BYTES):
        raise ValueError("expected the measured q116 executable, its exact probe receipt and the original 300 surfaces")
    output = args.output
    output.mkdir()
    boundary = args.reuse_boundary
    if boundary is None:
        boundary = output / "boundary"
        replay_pair(args.model, args.source, boundary,
                    (("continuous", BOUNDARY_CONTROL_START, PHASE_PERIOD + 2), ("cold", SPLIT, 2)))
    proof = {"scope": "q116 all-intra slice-boundary and ordered packet replay",
             "physical_hardware": False, "routed_timing": False, "model_sha256": pins["q116_saved_model_sha256"],
             "model_receipt_sha256": pins["q116_probe_receipt_sha256"], "source_sha256": profile["source_sha256"],
             "boundary": check_boundary(boundary, profile)}
    proof_path = output / "shard-proof.json"
    proof_path.write_text(json.dumps(proof, indent=2) + "\n")
    if args.boundary_only:
        return
    print("Cold-start packet and cycle comparison passed at the matching phase. Starting both 150-picture shards.", flush=True)
    work = output / "slices"
    replay_pair(args.model, args.source, work, (("first", 0, SPLIT), ("second", SPLIT, SPLIT)))
    merged, tile_peaks = merge(output, (work / "first", work / "second"), profile)
    check_headers(args.ffmpeg, merged, profile)
    subprocess.run([sys.executable, HERE / "score_captured_stripe.py", args.source, merged, args.model_receipt,
                    output / "score", "--frames", str(PICTURES), "--ffmpeg", args.ffmpeg], check=True)
    proof.update(ordered_slices=[[0, SPLIT], [SPLIT, PICTURES]], maximum_tile_bytes_by_tile=tile_peaks,
                 all_intra_headers_verified=True,
                 merged_obu_sha256=digest(merged / "camera.av1.obu"),
                 full_score_sha256=digest(output / "score/result.json"))
    proof_path.write_text(json.dumps(proof, indent=2) + "\n")


if __name__ == "__main__":
    main()
