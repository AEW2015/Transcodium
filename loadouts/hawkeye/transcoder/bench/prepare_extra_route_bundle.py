#!/usr/bin/env python3
"""Package exact joined AVC/HEVC diagnostic captures for BAR0 hardware replay."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from farm_bar0_smoke import CODEC_FILES, digest, frame_paths, require
from prepare_smoke_bundle import compile_replay
from run_sram_campaign import ROUTE_PROFILES, WIDE_PROFILES


def prepare(output, receipt, persona, hevc_reference, count=None):
    entries = json.loads(receipt.read_text())
    input_ext, output_ext = CODEC_FILES[persona]
    cases = receipt.with_name("cases.txt")
    capture_path = receipt.with_name(f"capture.{output_ext}")
    require(digest(capture_path) == entries["capture_sha256"], "joined oracle capture mismatch")
    rows = [line.split() for line in cases.read_text().splitlines() if line.strip()]
    expected_count = (ROUTE_PROFILES | WIDE_PROFILES)[persona][1] if count is None else count
    require(expected_count > 0, "expected a positive replay picture count")
    if persona == 5:
        require(entries["pictures"] == expected_count, "AVC-to-AV1 picture count mismatch")
        require(digest(receipt.with_name("replay.log")) == entries["trace_sha256"], "AVC replay trace mismatch")
        rows = [line for line in rows if int(line[-1]) > 0]
        keyframes = [index % 3 == 0 for index in range(expected_count)]
    elif persona in WIDE_PROFILES:
        expected_geometry = {10: "1440p", 11: "uhd"}[persona]
        require(entries["geometry"] == expected_geometry and entries["capture_sha256"] == entries["oracle_sha256"],
                "wide HEVC to AV1 oracle or geometry mismatch")
        keyframes = [bool(frame["keyframe"]) for frame in entries["frames"]]
    else:
        require(entries["capture_sha256"] == entries["oracle_sha256"] and
                digest(cases) == entries["fixture_sha256"], "joined PCM oracle or case table mismatch")
        require(entries["input_codec"] == {"h264": "avc", "hevc": "hevc"}[input_ext], "input codec mismatch")
        keyframes = [bool(frame["keyframe"]) for frame in entries["frames"]]
    require(len(rows) == len(keyframes) == expected_count, "route picture count mismatch")

    capture = capture_path.read_bytes()
    sources = {}
    position = 0
    output.mkdir(parents=True)
    frames = []
    for index, (row, keyframe) in enumerate(zip(rows, keyframes, strict=True)):
        label, source, offset, size, _, _, encoded_size = row
        offset, size, encoded_size = int(offset), int(size), int(encoded_size)
        require(offset >= 0 and 0 < size <= (65536 if input_ext == "hevc" else 0x800000) and
                0 < encoded_size <= (65536 if output_ext == "obu" else 0x4c0000),
                f"route access unit outside the hardware window at {label}")
        if source not in sources:
            sources[source] = Path(source).read_bytes()
            if input_ext == "hevc":
                require(sha256(sources[source]).hexdigest() == hevc_reference["input_sha256"][source],
                        f"HEVC fixture changed at {label}")
            elif persona != 5:
                require(sha256(sources[source]).hexdigest() == entries["input_avc_sha256"],
                        f"AVC fixture changed at {label}")
        packet = sources[source][offset:offset + size]
        encoded = capture[position:position + encoded_size]
        require(len(packet) == size and len(encoded) == encoded_size, f"short fixture at {label}")
        random_access = True
        if input_ext == "hevc":
            headers = re.finditer(rb"\x00\x00(?:\x00)?\x01(.)", packet, re.DOTALL)
            random_access = any(16 <= (match[1][0] >> 1) & 63 <= 21 for match in headers)
        require(index > 0 or random_access, "fixture must begin at random access")
        packet_path, oracle_path = frame_paths(output, persona, index)
        packet_path.write_bytes(packet)
        oracle_path.write_bytes(encoded)
        frames.append({"pts": index * 3000, "random_access": random_access, "keyframe": keyframe,
                       "input_bytes": size, "input_sha256": sha256(packet).hexdigest(),
                       "output_bytes": encoded_size, "output_sha256": sha256(encoded).hexdigest()})
        position += encoded_size
    require(position == len(capture), "unused encoded oracle bytes")
    manifest = {"schema": 1, "persona_id": persona, "time_base": "1/90000",
                "bar_replay_sha256": compile_replay(output), "capture_sha256": entries["capture_sha256"],
                "i420_sha256": entries["decoders"], "frames": frames,
                "rtl_oracle_receipt_sha256": digest(receipt), "fixture_cases_sha256": digest(cases)}
    for field in ("output_size", "distinct_source_pictures"):
        if field in entries:
            manifest[field] = entries[field]
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Verified {len(frames)} exact pictures for persona {persona}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--persona", type=int, choices=range(5, 12), required=True)
    parser.add_argument("--hevc-reference", type=Path, required=True)
    parser.add_argument("--count", type=int, help="picture count from a separately verified fixture")
    args = parser.parse_args()
    prepare(args.output, args.receipt, args.persona, json.loads(args.hevc_reference.read_text()), args.count)


if __name__ == "__main__":
    main()
