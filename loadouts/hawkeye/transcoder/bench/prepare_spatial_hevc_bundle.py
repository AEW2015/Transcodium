#!/usr/bin/env python3
"""Stage the exact eight-GOP HEVC fixture for an Arria 10 AV1 replay."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from farm_bar0_smoke import digest, frame_paths, require
from prepare_smoke_bundle import compile_replay


PROFILES = {"1080p": (2, 1920, 1080), "1440p": (10, 2560, 1440), "uhd": (11, 3840, 2160)}


def prepare(fixture, output, profile, ffprobe):
    persona, width, height = PROFILES[profile]
    source_manifest = fixture / "manifest.json"
    source = json.loads(source_manifest.read_text())
    source_frames = source["frames"]
    golden = source["av1"][profile]
    obu = Path(golden["obu_path"])
    input_data = (fixture / "input.hevc").read_bytes()
    encoded = obu.read_bytes()
    distinct = len({frame["decoded_uhd_sha256"] for frame in source_frames})
    require(len(source_frames) == 24 and source["closed_gops"] == 8 and source["distinct_uhd_pictures"] == distinct >= 6,
            "expected eight closed GOPs and at least six independently decoded source pictures")
    require(sha256(input_data).hexdigest() == source["input_hevc_sha256"] and
            sha256(encoded).hexdigest() == golden["obu_sha256"], "fixture stream hash mismatch")
    require(len(set(source["stock_uhd_sha256"].values())) == 1 and
            set(golden["stock_decoders"]) == {"libdav1d", "libaom-av1"} and
            len(set(golden["stock_decoders"].values())) == 1, "fixture stock decoders disagree")
    raw = fixture / "input-uhd.i420"
    require(digest(raw) == source["stock_uhd_sha256"]["ffmpeg"], "decoded source fixture changed")
    probe = subprocess.run([str(ffprobe), "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "frame=key_frame,width,height", "-of", "json", str(obu)],
                           capture_output=True, text=True, check=True)
    keyframes = json.loads(probe.stdout)["frames"]
    require(len(keyframes) == len(source_frames) == len(golden["packet_sizes"]), "oracle picture count mismatch")

    frames = []
    offset = output_offset = 0
    output.mkdir(parents=True)
    for index, (frame, length, key) in enumerate(zip(source_frames, golden["packet_sizes"], keyframes, strict=True)):
        size = frame["bytes"]
        random_access = index % 3 == 0
        require(frame["sequence"] == index and frame["offset"] == offset and frame["inter"] == int(not random_access)
                and bool(key["key_frame"]) == random_access and (key["width"], key["height"]) == (width, height),
                f"wrong geometry or GOP boundary at picture {index}")
        packet = input_data[offset:offset + size]
        oracle = encoded[output_offset:output_offset + length]
        require(0 < size <= 65536 and 0 < length <= 65536 and len(oracle) == length and
                sha256(packet).hexdigest() == frame["sha256"], f"invalid or incomplete picture {index}")
        destination, expected = frame_paths(output, persona, index)
        destination.write_bytes(packet)
        expected.write_bytes(oracle)
        frames.append({"pts": index * 3000, "random_access": random_access, "keyframe": random_access,
                       "input_bytes": size, "input_sha256": frame["sha256"], "output_bytes": length,
                       "output_sha256": sha256(oracle).hexdigest()})
        offset += size
        output_offset += length
    require(offset == len(input_data) and output_offset == len(encoded), "unconsumed stream bytes")
    result = {"schema": 1, "persona_id": persona, "time_base": "1/90000", "output_size": [width, height],
              "distinct_source_pictures": distinct, "closed_gops": 8, "capture_sha256": golden["obu_sha256"],
              "bar_replay_sha256": compile_replay(output), "source_manifest_sha256": digest(source_manifest),
              "i420_sha256": golden["stock_decoders"], "frames": frames}
    (output / "manifest.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"Staged {len(frames)} verified {width}×{height} AV1 outputs from {distinct} distinct HEVC source pictures.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--profile", choices=PROFILES, required=True)
    parser.add_argument("--ffprobe", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.fixture, args.output, args.profile, args.ffprobe)


if __name__ == "__main__":
    main()
