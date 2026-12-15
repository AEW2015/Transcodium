#!/usr/bin/env python3
"""Open a fresh libaom decoder at every measured periodic keyframe."""
import argparse
import json
from pathlib import Path
import subprocess

from measure import check_cadence
from check import FFMPEG, RAW, IVF_HEADER, IVF_FRAME, file_hash, require


def verify(folder):
    meta = json.loads((folder/"manifest.json").read_text())
    evidence = json.loads((folder/"measured/verified.json").read_text())
    cadence = check_cadence(folder, "quality90g30")
    require(evidence["cadence"] == cadence and evidence["ivf_sha256"] == cadence["ivf_sha256"]
            and evidence["manifest_sha256"] == file_hash(folder/"manifest.json"),
            "capture changed since scoring")
    n = len(meta["frames"])
    require(n == evidence["decoded"] == len(evidence["picture_sha256"]), "missing frame hashes")
    starts = cadence["keyframe_indices"]
    command = [FFMPEG, "-v", "error", "-xerror", "-copyts", "-threads", "2",
               "-c:v", "libaom-av1", "-f", "ivf", "-i", "pipe:0", "-map", "0:v",
               "-pix_fmt", "yuv420p", "-fps_mode", "passthrough", "-enc_time_base", "demux",
               "-f", "framehash", "-hash", "sha256", "pipe:1"]
    with (folder/meta["av1_path"]).open("rb") as stream:
        header = list(IVF_HEADER.unpack(stream.read(IVF_HEADER.size)))
        for first, end in zip(starts, starts[1:]+[n]):
            # Keep every packet and timestamp intact. Only the entry count
            # in the small IVF wrapper changes between standalone streams.
            header[8] = end-first
            segment = bytearray(IVF_HEADER.pack(*header))
            for row in meta["frames"][first:end]:
                segment += stream.read(IVF_FRAME.size+row["av1_packet_bytes"])
            result = subprocess.run(command, check=True, input=segment, stdout=subprocess.PIPE)
            rows = [line.split(",") for line in result.stdout.decode().splitlines()
                    if line and not line.startswith("#")]
            require(len(rows) == end-first, f"incomplete decode at keyframe {first}")
            for i, fields in enumerate(rows, first):
                require(int(fields[2]) == meta["frames"][i]["pts"] and int(fields[4]) == RAW
                        and fields[5].strip() == evidence["picture_sha256"][i],
                        f"libaom restart differs from continuous dav1d at frame {i}")
        require(not stream.read(1), "trailing native data")
    return dict(board=folder.parent.name, clip=folder.name, ivf_sha256=cadence["ivf_sha256"],
                image_sha256=evidence["image_sha256"], independent_decodes=len(starts),
                matching_pixels_and_pts=n)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, nargs="+")
    args = parser.parse_args()
    print(json.dumps([verify(path.resolve()) for path in args.capture], indent=2))
