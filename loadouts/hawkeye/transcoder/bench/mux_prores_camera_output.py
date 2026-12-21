#!/usr/bin/env python3
"""Stream-copy a verified Blackmagic camera capture at the original cadence."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from prepare_prores_camera_native import require


def mux(report, encoded, output, ffmpeg, ffprobe):
    codec, container = {1: ("av1", "obu"), 4: ("hevc", "hevc")}[report["persona_id"]]
    require(report["source_time_base"] == "1/30000", "unexpected camera time base")
    count = report["retained_group_picture_count"]
    rows = report["replay_timestamp_map"][:count]
    capture = encoded.read_bytes()
    require(len(rows) == count and sha256(capture).hexdigest() == report["retained_group_sha256"],
            "encoded group differs from the verified capture")

    position = 0
    timestamps = []
    for index, row in enumerate(rows):
        end = position + row["output_bytes"]
        require(position < end <= len(capture) and row["sequence"] == index and
                sha256(capture[position:end]).hexdigest() == row["output_sha256"],
                f"encoded picture {index} differs from the verified capture")
        position = end
        if row["original_index"] == len(timestamps):
            require(index == len(timestamps), "distinct source pictures must precede replayed pictures")
            ticks = len(timestamps) * 1001
            expected = {"pts": ticks, "dts": ticks, "duration": 1001}
            require((row["source_pts"], row["source_dts"], row["duration"]) == (ticks, ticks, 1001),
                    f"source picture {index} differs from the Blackmagic camera cadence")
            timestamps.append(expected)
        else:
            require(0 <= row["original_index"] < len(timestamps), "source picture indices skip or change order")
    require(position == len(capture) and timestamps, "incomplete verified group")

    with TemporaryDirectory(prefix="hawkeye-camera-mux-", dir=output.parent) as directory:
        staged = Path(directory) / "camera.mp4"
        # setts evaluates packet timestamps in the demuxer's time base.
        ticks = "1001/(30000*TB)"
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-f", container, "-i", encoded,
                        "-map", "0:v:0", "-c:v", "copy", "-bsf:v",
                        f"setts=pts=N*{ticks}:dts=N*{ticks}:duration={ticks}",
                        "-frames:v", str(len(timestamps)), "-video_track_timescale", "30000", staged], check=True)
        metadata = json.loads(subprocess.check_output([
            ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
            "packet=pts,dts,duration:stream=codec_name,width,height,time_base,avg_frame_rate",
            "-of", "json", staged,
        ]))
        require(metadata["packets"] == timestamps and metadata["streams"] == [dict(
            codec_name=codec, width=1920, height=1080, time_base="1/30000", avg_frame_rate="30000/1001",
        )], "the MP4 does not preserve the source cadence, codec, or visible geometry")
        output.hardlink_to(staged)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("encoded_group", type=Path)
    parser.add_argument("output_mp4", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    args = parser.parse_args()
    mux(json.loads(args.receipt.read_text()), args.encoded_group, args.output_mp4, args.ffmpeg, args.ffprobe)


if __name__ == "__main__":
    main()
