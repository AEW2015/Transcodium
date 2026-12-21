#!/usr/bin/env python3
"""Bind the first three displayed Sony surfaces to the original native timeline."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "b_same_instance_picture/sony-initial-presentation-with-b.json"
WIDTH, HEIGHT = 3840, 2160


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def require(condition, description):
    if not condition:
        raise ValueError(description)


def verify(args):
    previous = json.loads(PREVIOUS.read_text())
    au2 = json.loads(args.au2_proof.read_text())
    require(au2["native_au"] == 2 and au2["presentation_index"] == 1 and au2["full_i420_raster"] is True and
            au2["native_vcls"] == list(range(1, 9)) and au2["global_reset_between_vcl"] is False and
            au2["packet_manifest_sha256"] == previous["packet_manifest_sha256"] and au2["source_time_base"] == previous["time_base"],
            "expected complete native AU2 RTL capture in the original timeline")
    paths = {0: args.au0, 1: args.au1, 2: args.au2}
    expected_size = WIDTH * HEIGHT * 3 // 2
    hashes = {}
    for au, path in paths.items():
        require(path.stat().st_size == expected_size, f"native AU{au} I420 dimensions differ")
        hashes[au] = digest(path)
    require(au2["required_au0_i420_sha256"] == hashes[0] and any(
            obs["assembled_i420_sha256"] == au2["stock_i420_sha256"] == hashes[2] and
            obs["stock_matched_i420_samples"] == expected_size for obs in au2["observations"]), "AU2 or its pinned AU0 reference differs")
    timeline = previous["pictures_in_presentation_order"][:3]
    require([picture["native_au"] for picture in timeline] == [1, 2, 0] and [picture["presentation_index"] for picture in timeline] == [0, 1, 2],
            "the three captured surfaces do not occupy the original contiguous presentation prefix")
    for picture in timeline:
        au = picture["native_au"]
        if au == 2:
            require((picture["pts"], picture["dts"]) == (au2["source_pts"], au2["source_dts"]), "native AU2 signed timestamps differ")
            picture["raster"] = {"origin": "rtl_i420_capture", "sha256": hashes[au], "proof_sha256": digest(args.au2_proof)}
        else:
            require(picture["raster"]["sha256"] == hashes[au], f"native decoded AU{au} surface differs")
    return {"packet_manifest_sha256": previous["packet_manifest_sha256"], "time_base": previous["time_base"],
            "unsigned_board_timestamp_offset_ticks": previous["unsigned_board_timestamp_offset_ticks"],
            "width": WIDTH, "height": HEIGHT, "pixel_format": "i420", "prior_native_presentation_sha256": digest(PREVIOUS),
            "first_contiguous_presentation_aus": [1, 2, 0], "surfaces": timeline}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("au0", "au1", "au2", "au2_proof"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(verify(args), indent=2) + "\n"
    if args.output:
        args.output.write_text(report)
    else:
        print(report, end="")


if __name__ == "__main__":
    main()
