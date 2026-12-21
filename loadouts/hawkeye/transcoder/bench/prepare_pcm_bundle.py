#!/usr/bin/env python3
"""Prepare a checked ProRes-to-PCM route bundle for the farm BAR0 replay."""

import argparse
import hashlib
import json
from pathlib import Path

from farm_bar0_smoke import digest, require
from prepare_smoke_bundle import compile_replay


def prepare(output, receipt, prores_bundle):
    reference = json.loads(receipt.read_text())
    inputs = json.loads((prores_bundle / "manifest.json").read_text())
    codec = reference["output_codec"]
    persona, extension = {"avc": (3, "h264"), "hevc": (4, "hevc")}[codec]
    capture_path = receipt.with_name(f"capture.{extension}")
    cases_path = receipt.with_name("cases.txt")
    require(digest(cases_path) == reference["fixture_sha256"], "case table differs from the PCM receipt")
    capture_hash = digest(capture_path)
    require(capture_hash == reference["capture_sha256"] == reference["oracle_sha256"], "PCM oracle mismatch")
    require(reference["output_capacity"] == 0x4c0000, "PCM output capacity mismatch")
    cases = [line.split() for line in cases_path.read_text().splitlines() if line.strip()]
    require(len(cases) == len(inputs["frames"]) == len(reference["frames"]) == 6, "incomplete PCM replay")

    capture = capture_path.read_bytes()
    pictures = []
    position = 0
    for sequence, (case, input_info, result) in enumerate(zip(cases, inputs["frames"], reference["frames"], strict=True)):
        label, compressed, offset, size, _, _, output_bytes = case
        offset, size, output_bytes = int(offset), int(size), int(output_bytes)
        require(offset >= 0 and 0 < size <= 0x800000 and 0 < output_bytes <= reference["output_capacity"],
                f"invalid frame extent at {label}")
        require(result["bytes"] == output_bytes and result["keyframe"] == 1, f"invalid PCM result at {label}")
        with Path(compressed).open("rb") as source:
            source.seek(offset)
            packet = source.read(size)
        packet_hash = hashlib.sha256(packet).hexdigest()
        require(size == len(packet) == input_info["input_bytes"] and packet_hash == input_info["input_sha256"],
                f"ProRes input differs from the physical fixture at {label}")
        encoded = capture[position:position + output_bytes]
        require(len(encoded) == output_bytes, f"short PCM unit at {label}")
        pictures.append((packet, encoded, {"pts": input_info["pts"], "random_access": True, "keyframe": True,
                                          "input_bytes": size, "input_sha256": packet_hash,
                                          "output_bytes": output_bytes,
                                          "output_sha256": hashlib.sha256(encoded).hexdigest()}))
        position += output_bytes
    require(position == len(capture), "unused bytes remain in the PCM oracle")

    output.mkdir(parents=True)
    for sequence, (packet, encoded, _) in enumerate(pictures):
        (output / f"frame-{sequence}.prores").write_bytes(packet)
        (output / f"frame-{sequence}.{extension}").write_bytes(encoded)
    manifest = {"schema": 1, "persona_id": persona, "time_base": inputs["time_base"],
                "bar_replay_sha256": compile_replay(output), "capture_sha256": capture_hash,
                "frames": [frame for _, _, frame in pictures], "i420_sha256": reference["decoders"],
                "rtl_oracle_receipt_sha256": digest(receipt), "fixture_cases_sha256": digest(cases_path)}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Verified {len(cases)} ProRes packets and {len(capture)} exact {codec.upper()} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("prores_bundle", type=Path)
    args = parser.parse_args()
    prepare(args.output, args.receipt, args.prores_bundle)


if __name__ == "__main__":
    main()
