#!/usr/bin/env python3
"""Split an exact joined-RTL HEVC-to-AV1 receipt into hardware replay inputs."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

from farm_bar0_smoke import digest, require
from prepare_smoke_bundle import compile_replay


def decode_hash(ffmpeg, decoder, capture, count):
    run = subprocess.run([str(ffmpeg), "-hide_banner", "-loglevel", "error", "-xerror",
                          "-c:v", decoder, "-f", "obu", "-i", str(capture),
                          "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"],
                         capture_output=True, check=True)
    require(len(run.stdout) == count * 1920 * 1080 * 3 // 2, f"unexpected decoded extent for {decoder}")
    return hashlib.sha256(run.stdout).hexdigest()


def prepare(output, receipt, ffmpeg):
    reference = json.loads(receipt.read_text())
    require(reference["codec"] == "hevc", "expected a joined HEVC receipt")
    cases = Path(reference["fixture"])
    capture_path = receipt.with_name("capture.obu")
    require(digest(cases) == reference["case_table_sha256"], "case table differs from the RTL receipt")
    require(digest(capture_path) == reference["capture_sha256"], "capture differs from the RTL receipt")
    declarations = [line.split() for line in cases.read_text().splitlines() if line.strip()]
    require(len(declarations) == len(reference["frame_service_ms"]) and declarations, "incomplete RTL receipt")
    decoder_hashes = {decoder: decode_hash(ffmpeg, decoder, capture_path, len(declarations))
                      for decoder in ("libdav1d", "libaom-av1")}
    require(len(set(decoder_hashes.values())) == 1, "independent decoders disagree")
    recorded_hashes = json.loads(receipt.with_name("independent-decoders.json").read_text())
    require(decoder_hashes == recorded_hashes, "decoded planes differ from the archived replay")

    capture = capture_path.read_bytes()
    sources = {}
    pairs = []
    position = 0
    for index, declaration in enumerate(declarations):
        label, source, start, byte_count, _, _, output_bytes = declaration
        start, byte_count, output_bytes = int(start), int(byte_count), int(output_bytes)
        require(start >= 0 and 0 < byte_count <= 65536 and 0 < output_bytes <= 65536,
                f"unsupported HEVC input or AV1 output size at {label}")
        if source not in sources:
            sources[source] = Path(source).read_bytes()
            require(hashlib.sha256(sources[source]).hexdigest() == reference["input_sha256"][source],
                    f"compressed fixture mismatch at {label}")
        packet = sources[source][start:start + byte_count]
        encoded = capture[position:position + output_bytes]
        require(len(packet) == byte_count and len(encoded) == output_bytes, f"short fixture at {label}")
        headers = re.finditer(rb"\x00\x00(?:\x00)?\x01(.)", packet, re.DOTALL)
        random_access = any(16 <= (match[1][0] >> 1) & 0x3f <= 21 for match in headers)
        require(index > 0 or random_access, "HEVC replay must begin at random access")
        pairs.append((packet, encoded, random_access))
        position += output_bytes
    require(position == len(capture), "unused bytes remain in the AV1 oracle")

    output.mkdir(parents=True)
    frames = []
    for index, (packet, encoded, random_access) in enumerate(pairs):
        (output / f"frame-{index}.hevc").write_bytes(packet)
        (output / f"frame-{index}.obu").write_bytes(encoded)
        frames.append({"pts": index * 3000, "random_access": random_access,
                       "input_bytes": len(packet), "input_sha256": hashlib.sha256(packet).hexdigest(),
                       "output_bytes": len(encoded), "output_sha256": hashlib.sha256(encoded).hexdigest()})
    manifest = {"schema": 1, "persona_id": 2, "time_base": "1/90000", "frames": frames,
                "bar_replay_sha256": compile_replay(output),
                "fixture_cases_sha256": digest(cases), "rtl_oracle_receipt_sha256": digest(receipt),
                "capture_sha256": digest(capture_path), "i420_sha256": decoder_hashes}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Verified {len(frames)} HEVC packets, {len(capture)} AV1 bytes and both independent decoders")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--ffmpeg", type=Path, default=Path("ffmpeg"))
    args = parser.parse_args()
    prepare(args.output, args.receipt, args.ffmpeg)


if __name__ == "__main__":
    main()
