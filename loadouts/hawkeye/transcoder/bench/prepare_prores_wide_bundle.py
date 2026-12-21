#!/usr/bin/env python3
"""Package exact larger-raster ProRes-to-AV1 RTL output for a board replay."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from farm_bar0_smoke import digest, require
from prepare_smoke_bundle import compile_replay


def prepare(output, receipt):
    reference = json.loads(receipt.read_text())
    cases = receipt.with_name("cases.txt")
    rows = [line.split() for line in cases.read_text().splitlines() if line.strip()]
    frames = reference["frames"]
    require(len(rows) == len(frames) == 6, "expected six complete ProRes cases")
    capture_path = receipt.with_name("capture.obu")
    require(digest(capture_path) == reference["capture_sha256"] == digest(receipt.with_name("expected.obu")),
            "the joined encoding differs from the verified AV1 oracle")
    require(len(set(reference["decoded_sha256"].values())) == 1, "independent AV1 decoder hashes disagree")

    source = Path(rows[0][1])
    fixture = source.with_name("manifest.json")
    metadata = json.loads(fixture.read_text())
    require(digest(source) == metadata["sha256"][source.name], "the compressed ProRes source changed")
    compressed = source.read_bytes()
    encoded = capture_path.read_bytes()
    offset = 0
    output.mkdir(parents=True)
    manifest_frames = []
    for index, (row, frame) in enumerate(zip(rows, frames, strict=True)):
        label, path, start, size, _, _, produced = row
        start, size, produced = int(start), int(size), int(produced)
        require(Path(path) == source and start >= 0 and 0 < size <= 0x800000 and 0 < produced <= 0x10000,
                f"invalid source or output window for {label}")
        packet = compressed[start:start + size]
        obu = encoded[offset:offset + produced]
        require(len(packet) == size and packet[4:8] == b"icpf" and len(obu) == produced == frame["bytes"],
                f"invalid picture boundary at {label}")
        (output / f"frame-{index}.prores").write_bytes(packet)
        (output / f"frame-{index}.obu").write_bytes(obu)
        manifest_frames.append({"pts": metadata["frames"][index]["pts"], "random_access": True,
                                "keyframe": bool(frame["keyframe"]), "input_bytes": size,
                                "input_sha256": sha256(packet).hexdigest(), "output_bytes": produced,
                                "output_sha256": sha256(obu).hexdigest()})
        offset += produced
    require(offset == len(encoded), "unaccounted AV1 bytes")
    geometry = reference["output"]
    manifest = {"schema": 1, "persona_id": 1, "time_base": metadata["time_base"],
                "output_size": [geometry["width"], geometry["height"]], "distinct_source_pictures": 6,
                "bar_replay_sha256": compile_replay(output), "capture_sha256": reference["capture_sha256"],
                "i420_sha256": reference["decoded_sha256"], "frames": manifest_frames,
                "rtl_oracle_receipt_sha256": digest(receipt), "fixture_cases_sha256": digest(cases),
                "fixture_manifest_sha256": digest(fixture), "output_geometry": geometry}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Verified six exact ProRes to AV1 outputs at {reference['output']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    prepare(args.output, args.receipt)


if __name__ == "__main__":
    main()
