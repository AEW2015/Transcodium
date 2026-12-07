"""Exercise base and enhanced decoding of external, in-band LCEVC samples."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import statistics
import time

from codec_controls import binary_record, check, ffmpeg, file_sha256


def decode(args, path, enhanced):
    # Ask the same H.264 decoder to export enhancement metadata for the
    # base case. Without that flag libavcodec applies the enhancement.
    options = [] if enhanced else ["-export_side_data", "+enhancements"]
    start = time.perf_counter()
    text = check(ffmpeg(args.ffmpeg) + ["-threads:v", "1", *options, "-i", str(path),
        "-map", "0:v:0", "-an", "-frames:v", str(args.frames), "-fps_mode", "passthrough",
        "-c:v", "rawvideo", "-threads:v", "1", "-pix_fmt", "yuv420p", "-f", "framehash", "-"])
    elapsed = time.perf_counter() - start
    geometry = re.search(r"^#dimensions 0: (\d+)x(\d+)$", text, re.M)
    timebase = re.search(r"^#tb 0: (\d+/\d+)$", text, re.M)
    rows = [tuple(item.strip() for item in line.split(","))
            for line in text.splitlines() if line and not line.startswith("#")]
    if len(rows) != args.frames or not geometry or not timebase:
        raise ValueError(f"{path.name}: missing geometry, timeline, or decoded frames")
    width, height = map(int, geometry.groups())
    if any(int(row[4]) != width * height * 3 // 2 for row in rows):
        raise ValueError(f"{path.name}: inconsistent output raster size")
    return {"size": [width, height], "frame_count": len(rows), "time_base": timebase.group(1),
            "pts": [int(row[2]) for row in rows],
            "ordered_frame_hashes_sha256": hashlib.sha256("".join(row[-1] for row in rows).encode()).hexdigest(),
            "wall_seconds": round(elapsed, 6), "decode_fps": round(args.frames / elapsed, 3)}


def trials(args, paths, enhanced):
    batches, run_fps = [], []
    for _ in range(args.repetitions):
        start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=len(paths)) as pool:
            futures = [pool.submit(decode, args, path, enhanced) for path in paths]
            batches.append([job.result() for job in futures])
        run_fps.append(round(args.frames * len(paths) / (time.perf_counter() - start), 3))
    reports = []
    for index, lane in enumerate(zip(*batches)):
        first = lane[0]
        for other in lane[1:]:
            if (other["size"], other["time_base"], other["pts"]) != (
                    first["size"], first["time_base"], first["pts"]):
                raise ValueError("LCEVC output geometry or timeline changed between trials")
        hashes = [result["ordered_frame_hashes_sha256"] for result in lane]
        if not enhanced and len(set(hashes)) != 1:
            raise ValueError("base-layer decoded samples changed between trials")
        reports.append({"lane": index, **first,
                        "wall_seconds": round(statistics.median(row["wall_seconds"] for row in lane), 6),
                        "decode_fps": round(statistics.median(row["decode_fps"] for row in lane), 3),
                        "frame_hash_trials": hashes})
    return {"aggregate_decode_fps": round(statistics.median(run_fps), 3),
            "aggregate_decode_fps_trials": run_fps, "lanes": reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg built with liblcevc_dec")
    parser.add_argument("--sdk-version", help="version of the liblcevc_dec used by the binary")
    parser.add_argument("--frames", type=int, default=24)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--streams", type=int, nargs="+", choices=(1, 2, 4), default=[1, 2, 4])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("inputs", type=Path, nargs="+")
    args = parser.parse_args()
    if args.frames < 1 or args.repetitions < 1 or len(args.inputs) < max(args.streams):
        parser.error("supply one input per lane and positive frames and repetitions")
    cases = []
    for streams in args.streams:
        paths = [path.resolve() for path in args.inputs[:streams]]
        base, enhanced = trials(args, paths, False), trials(args, paths, True)
        for lower, upper in zip(base["lanes"], enhanced["lanes"], strict=True):
            if lower["size"] == upper["size"] or lower["time_base"] != upper["time_base"] or lower["pts"] != upper["pts"]:
                raise ValueError("the fixture did not yield larger, timestamp-aligned enhanced pictures")
        cases.append({"streams": streams, "base": base, "enhanced": enhanced})
        print(f"LCEVC: base and enhanced decoding measured on {streams} stream(s)", flush=True)
    report = {"schema_version": 1, "measurement": "host decode-only MPEG-5 LCEVC",
              "ffmpeg_version": check([args.ffmpeg, "-version"]).splitlines()[0],
              "binary": binary_record(args.ffmpeg), "lcevc_sdk_version": args.sdk_version,
              "fixture": "in-band LCEVC and AVC in MPEG-TS from the public Shaka/V-Nova 480p demo",
              "frames_per_stream": args.frames, "repetitions": args.repetitions,
              "inputs": [{"name": path.name, "sha256": file_sha256(path)} for path in args.inputs],
              "runs": cases}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
