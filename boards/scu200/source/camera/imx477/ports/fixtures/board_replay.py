#!/usr/bin/env python3
"""Check saved replay or paired output offline using an explicit oracle executable."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from check import FFMPEG, RAW, IVF_FRAME, capture, file_hash, require, sha
from score_fpga_av1 import crop_i420


def oracle_checks(folder, data, report, columns, oracle):
    n = len(data["frames"])
    with TemporaryDirectory() as work:
        out = Path(work)
        ref = out/"visible.i420"
        crop_i420(folder/data["reference_path"], ref, 1920, 1080, 1920, 1088, n)
        subprocess.run([oracle, "80", "--fixed-tile", out, ref, "1088", str(n)],
                       check=True, stdout=subprocess.DEVNULL)
        with (folder/data["av1_path"]).open("rb") as ivf, (out/"tile-recon.i420").open("rb") as recon:
            ivf.seek(32)
            for i in range(n):
                size, pts = IVF_FRAME.unpack(ivf.read(12))
                packet = ivf.read(size)
                payloads = [(out/f"tile-{i}-{j}.bin").read_bytes() for j in range(columns)]
                size_field = (len(payloads[0])-1).to_bytes(3, "little") if columns == 2 else b""
                require(all(payloads) and packet.endswith(size_field + b"".join(payloads)),
                        f"AV1 payload mismatch at {i}")
                require(sha(recon.read(RAW)) == report["picture_sha256"][i],
                        f"independent reconstruction mismatch at {i}")
            require(not recon.read(1), "trailing oracle pixels")
    return dict(tiles=columns, oracle_sha256=file_hash(oracle), oracle_tiles_matched=n*columns,
                oracle_reconstructions_matched=n)


def verify(folder, columns, oracle):
    manifest = folder/"manifest.json"
    report = capture(manifest, FFMPEG)
    data = json.loads(manifest.read_text())
    require(data["capture_mode"] == "replay", "expected PCIe replay")
    times = [row["completion_time_s"] for row in data["frames"]]
    require(all(t > prev for t,prev in zip(times, [0]+times[:-1])), "completion time regression")
    n = len(times)
    report.update(oracle_checks(folder, data, report, columns, oracle))
    intervals = [b-a for a,b in zip(times, times[1:])]
    report.update(evidence="Saved SCU200 replay manifest", image_sha256=data["image_sha256"],
                  seconds=times[-1], first_s=times[0],
                  steady_jobs_per_second=(n-1)/(times[-1]-times[0]) if n > 1 else None,
                  longest_interval_s=max(intervals, default=None),
                  intervals_over_1_30_s=sum(t>1/30 for t in intervals),
                  jobs_per_second=n/times[-1], input_MB_s=n*RAW/1e6/times[-1],
                  result_MB_s=report["av1_bytes"]/1e6/times[-1])
    report.pop("pts_fps")  # Synthetic 30 fps IVF timestamps do not measure PCIe throughput.
    return report


def paired(folder, columns, oracle, image=None, evidence_path=None):
    manifest = folder/"manifest.json"
    data = json.loads(manifest.read_text())
    require(data["schema_version"] == 2 and data.get("reference_path"),
            "expected a schema-2 recording made with --save-raw")
    report = capture(manifest, FFMPEG)
    rows, counters = data["frames"], data["counters"]
    require(counters["decoded"] == len(rows), "live decode count mismatch")
    for key in ("capture_drops", "pairing_drops", "sensor_id_gaps"):
        require(counters[key] == 0, f"nonzero {key}")
    for key in ("dma_drops", "raw_overflows"):
        require(counters.get(key) in (None, 0), f"nonzero {key}")

    evidence = evidence_path or folder/"pairs.jsonl"
    events = [json.loads(line) for line in evidence.read_text().splitlines()]
    require(len(events) == len(rows)+1 and events[-1] == dict(type="summary", **counters),
            "pair count or live summary mismatch")
    with (folder/data["reference_path"]).open("rb") as raw:
        for i, row in enumerate(rows):
            frame_id = row["frame_id"]
            want = dict(type="pair", epoch=row["epoch"], sensor_frame_id=frame_id,
                        raw_frame_id=frame_id, av1_frame_id=frame_id,
                        capture_timestamp_ns=row["capture_timestamp"]*1_000_000_000//row["capture_timestamp_hz"],
                        raw_bytes=RAW, av1_bytes=row["av1_packet_bytes"], width=1920, height=1080,
                        coded_height=1088, raw_complete=True, av1_complete=True, decoded=True,
                        raw_sha256=sha(raw.read(RAW)))
            for key, value in want.items():
                require(events[i].get(key) == value, f"pair event {key} mismatch at {i}")
    report.update(evidence="Saved schema-2 pairs", pairs_sha256=file_hash(evidence),
                  raw_hashes_matched=len(rows), counters=counters,
                  **oracle_checks(folder, data, report, columns, oracle))
    if image is not None:
        # The schema-2 recorder does not include the programmed image identity.
        report.update(image_sha256=file_hash(image), image_source="supplied separately")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    replay = commands.add_parser("verify", help="check a saved schema-1 replay")
    pairs = commands.add_parser("paired", help="check saved schema-2 raw frames, hashes and pair events")
    for action in replay, pairs:
        action.add_argument("capture", type=Path, help="folder containing manifest.json")
        action.add_argument("--tiles", type=int, choices=(1, 2), default=1)
        action.add_argument("--oracle", type=Path, required=True, help="trusted matching executable")
    pairs.add_argument("--image", type=Path, help="record the hash of a separately supplied image file")
    pairs.add_argument("--evidence-path", type=Path, help="override pairs.jsonl location")
    args = parser.parse_args()
    try:
        oracle = args.oracle.resolve(strict=True)
        if args.action == "paired":
            result = paired(args.capture, args.tiles, oracle, args.image, args.evidence_path)
        else:
            result = verify(args.capture, args.tiles, oracle)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, indent=2))
