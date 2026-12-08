#!/usr/bin/env python3
"""Extract original UHD ProRes packets and timestamps for HawkEye replay."""

import argparse
from fractions import Fraction
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


UHD = (3840, 2160)
MAX_SLOT_BYTES = 4194176


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def packet_metadata(framehash, count):
    if "#codec_id 0: prores" not in framehash or "#dimensions 0: 3840x2160" not in framehash:
        raise ValueError("expected an unchanged 3840x2160 ProRes video track")
    time_base = re.search(r"^#tb 0: (\d+/\d+)$", framehash, re.MULTILINE)
    if time_base is None:
        raise ValueError("FFmpeg framehash omitted the native timestamp time base")
    rows = []
    for line in framehash.splitlines():
        if not line or line.startswith("#"):
            continue
        stream, dts, pts, duration, size, checksum = (field.strip() for field in line.split(","))
        stream, dts, pts, duration, size = map(int, (stream, dts, pts, duration, size))
        if stream != 0 or dts != pts or duration <= 0 or not 28 <= size <= MAX_SLOT_BYTES:
            raise ValueError(f"packet {len(rows)} has unsupported timestamps or extent")
        if not re.fullmatch(r"[0-9a-f]{64}", checksum):
            raise ValueError(f"packet {len(rows)} has an invalid SHA-256")
        if rows and pts != rows[-1]["pts"] + rows[-1]["duration"]:
            raise ValueError(f"packet {len(rows)} has discontinuous timestamps")
        rows.append({"pts": pts, "dts": dts, "duration": duration, "input_bytes": size,
                     "input_sha256": checksum, "random_access": True})
    if len(rows) != count:
        raise ValueError(f"expected {count} consecutive packets, received {len(rows)}")
    return Fraction(time_base[1]), rows


def prepare(clip, output, count, ffmpeg):
    if count < 1:
        raise ValueError("frame count must be at least one")
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    source_hash = digest(clip)
    command = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-copyts", "-i", str(clip),
               "-map", "0:v:0", "-frames:v", str(count), "-c:v", "copy"]
    framehash = subprocess.check_output([*command, "-f", "framehash", "-"], text=True)
    time_base, rows = packet_metadata(framehash, count)

    with TemporaryDirectory(prefix="hawkeye-prores-packets-", dir=output.parent) as temporary:
        temporary = Path(temporary)
        packets = temporary / "packets.prores"
        subprocess.run([*command, "-f", "data", str(packets)], check=True)
        staged = temporary / "bundle"
        staged.mkdir(mode=0o700)
        with packets.open("rb") as stream:
            for sequence, row in enumerate(rows):
                size = row["input_bytes"]
                packet = stream.read(size)
                geometry = (int.from_bytes(packet[16:18], "big"), int.from_bytes(packet[18:20], "big"))
                if (int.from_bytes(packet[:4], "big") != size or packet[4:8] != b"icpf" or geometry != UHD or
                        sha256(packet).hexdigest() != row["input_sha256"]):
                    raise ValueError(f"packet {sequence} differs from the original UHD stream-copy packet")
                (staged / f"frame-{sequence}.prores").write_bytes(packet)
            if stream.read(1):
                raise ValueError("unused bytes after splitting the stream-copy packets")
        if digest(clip) != source_hash:
            raise ValueError("camera file changed during preparation")
        durations = {row["duration"] for row in rows}
        frame_rate = 1 / (time_base * durations.pop()) if len(durations) == 1 else None
        (staged / "input-manifest.json").write_text(json.dumps({
            "scope": "Original compressed ProRes packets from FFmpeg stream copy",
            "input_source": clip.name, "source_sha256": source_hash, "geometry": UHD,
            "codec": "prores", "time_base": str(time_base),
            "frame_rate": str(frame_rate) if frame_rate is not None else None, "frames": rows,
        }, indent=2) + "\n")
        staged.rename(output)
    return output / "input-manifest.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--frames", type=int, default=60)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    print(prepare(args.clip, args.output, args.frames, args.ffmpeg))


if __name__ == "__main__":
    main()
