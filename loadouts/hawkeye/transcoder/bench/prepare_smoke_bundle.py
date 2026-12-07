#!/usr/bin/env python3
"""Extract and validate exact ProRes and AV1 frame pairs for the farm smoke."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

from farm_bar0_smoke import digest, require


def compile_replay(output):
    binary = output / "hawkeye-bar-replay"
    host_source = Path(__file__).resolve().parent.parent / "shell/hawkeye_bar_replay.c"
    subprocess.run(["cc", "-static", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                    str(host_source), "-o", str(binary)], check=True)
    return digest(binary)


def prepare(output, cases, oracle, receipt, fixture, ffmpeg):
    capture = oracle.read_bytes()
    reference = json.loads(receipt.read_text())
    input_metadata = json.loads(fixture.read_text())
    require(reference["capture_sha256"] == hashlib.sha256(capture).hexdigest(),
            "capture differs from the RTL receipt")
    require(reference["source_sha256"] == digest(cases), "case table differs from the RTL receipt")
    declarations = [line.split() for line in cases.read_text().splitlines() if line.strip()]
    require(len(declarations) == reference["picture_count"] == len(reference["frames"]) == 6,
            "expected the complete six-picture RTL fixture")
    output.mkdir(parents=True)
    binary_hash = compile_replay(output)

    def arrange_frame(fields, sequence, position):
        label, source, start, input_bytes, _, _, output_bytes = fields
        start, input_bytes, output_bytes = int(start), int(input_bytes), int(output_bytes)
        info = reference["frames"][sequence]
        require(info["sequence"] == sequence and info["bytes"] == output_bytes,
                f"packet boundary differs from the RTL receipt at {label}")
        source = Path(source)
        require(digest(source) == input_metadata["sha256"]["input.prores"],
                f"compressed input differs from fixture manifest at {label}")
        with source.open("rb") as packet:
            packet.seek(start)
            word = packet.read(input_bytes)
        require(len(word) == input_bytes and int.from_bytes(word[:4], "big") == input_bytes and word[4:8] == b"icpf",
                f"invalid complete ProRes frame at {label}")
        expected = capture[position:position + output_bytes]
        require(len(expected) == output_bytes, f"truncated oracle at {label}")
        (output / f"frame-{sequence}.prores").write_bytes(word)
        (output / f"frame-{sequence}.obu").write_bytes(expected)
        return {"pts": input_metadata["frames"][sequence]["pts"],
                "input_bytes": input_bytes, "input_sha256": hashlib.sha256(word).hexdigest(),
                "output_bytes": output_bytes, "output_sha256": hashlib.sha256(expected).hexdigest()}

    frames = []
    position = 0
    for sequence, fields in enumerate(declarations):
        frame = arrange_frame(fields, sequence, position)
        position += frame["output_bytes"]
        frames.append(frame)
    require(position == len(capture), "leftover bytes after splitting the RTL capture")
    first = output / "frame-0.obu"
    decoders = {}
    for decoder in ("libdav1d", "libaom-av1"):
        run = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-xerror",
                              "-c:v", decoder, "-f", "obu", "-i", str(first),
                              "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"],
                             capture_output=True, check=True)
        require(len(run.stdout) == 1920 * 1080 * 3 // 2, f"unexpected decoded extent for {decoder}")
        decoders[decoder] = hashlib.sha256(run.stdout).hexdigest()
    require(len(set(decoders.values())) == 1, "first exact oracle picture decoders disagree")
    shutil.copyfile(receipt, output / "rtl-oracle.json")
    metadata = {"schema": 1, "bar_replay_sha256": binary_hash, "frames": frames,
                "first_i420_sha256": decoders, "fixture_cases_sha256": digest(cases),
                "fixture_manifest_sha256": digest(fixture), "time_base": input_metadata["time_base"],
                "rtl_oracle_receipt_sha256": digest(receipt), "capture_sha256": digest(oracle)}
    (output / "manifest.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(json.dumps(metadata, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("cases", type=Path)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    prepare(args.output, args.cases, args.oracle, args.receipt, args.fixture, args.ffmpeg)


if __name__ == "__main__":
    main()
