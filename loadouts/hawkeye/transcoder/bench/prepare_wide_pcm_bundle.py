#!/usr/bin/env python3
"""Package exact 1440p joined PCM captures for the HawkEye JTAG campaign."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from farm_bar0_smoke import CODEC_FILES, digest, frame_paths, require


def prepare(receipt, bundle, persona):
    output_size = [2560, 1440]
    window_bytes = 0x800000
    report = json.loads(receipt.read_text())
    input_codec, output_codec = CODEC_FILES[persona]
    cases = receipt.with_name("cases.txt")
    captured = receipt.with_name(f"capture.{output_codec}").read_bytes()
    oracle = report.get("oracle_sha256") or report["reference_output_sha256"]
    geometry = report["geometry"]
    require(geometry in ("2560x1440", output_size) and
            sha256(captured).hexdigest() == report["capture_sha256"] == oracle,
            "the joined 1440p receipt and encoded oracle differ")
    frame_reports = report["frames"]
    rows = [line.split() for line in cases.read_text().splitlines() if line.strip()]
    require(len(rows) == len(frame_reports) >= 6 and len(set(report["decoded_sha256"].values())) == 1,
            "the joined fixture or stock decode verification is incomplete")
    frames = []
    source_inputs = {}
    position = 0
    bundle.mkdir(parents=True)
    for sequence, (row, result) in enumerate(zip(rows, frame_reports, strict=True)):
        label, source, offset, size, *_, encoded_size = row
        offset, size, encoded_size = int(offset), int(size), int(encoded_size)
        require(result["bytes"] == encoded_size and result["keyframe"] == 1 and
                Path(source).suffix == f".{input_codec}" and offset >= 0 and
                0 < size <= (65536 if input_codec == "hevc" else window_bytes) and 0 < encoded_size <= window_bytes,
                f"unsupported PCM replay picture {label}")
        if source not in source_inputs:
            source_inputs[source] = Path(source).read_bytes()
        packet = source_inputs[source][offset:offset + size]
        expected = captured[position:position + encoded_size]
        require(len(packet) == size and len(expected) == encoded_size, f"incomplete picture {label}")
        packet_path, oracle_path = frame_paths(bundle, persona, sequence)
        packet_path.write_bytes(packet)
        oracle_path.write_bytes(expected)
        frames.append({"pts": sequence * 3000, "random_access": input_codec != "hevc" or sequence % 3 == 0,
                       "keyframe": True, "input_bytes": size, "input_sha256": sha256(packet).hexdigest(),
                       "output_bytes": encoded_size, "output_sha256": sha256(expected).hexdigest()})
        position += encoded_size
    require(position == len(captured), "unused encoded oracle bytes")
    manifest = {"schema": 1, "persona_id": persona, "time_base": "1/90000", "output_size": output_size,
                "capture_sha256": oracle, "i420_sha256": report["decoded_sha256"], "frames": frames,
                "distinct_source_pictures": report.get("distinct_source_pictures", 6),
                "rtl_oracle_receipt_sha256": digest(receipt), "fixture_cases_sha256": digest(cases)}
    (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Staged {len(frames)} exact 1440p PCM pictures for persona {persona}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--persona", type=int, choices=(3, 4, 6, 7, 8, 9), required=True)
    args = parser.parse_args()
    prepare(args.receipt, args.bundle, args.persona)


if __name__ == "__main__":
    main()
