#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Select the frozen 30 fps Avant camera replay from the SCU200 clip fixtures."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from quality import FRAME_BYTES, WIDTH, HEIGHT, digest, frame_count


SCENES = ("Boat", "FoodMarket", "DinnerScene", "RollerCoaster")
INDICES = (0, 2, 4, 6, 8, 10)


def checked_planes(frame, hashes):
    if len(frame) != FRAME_BYTES:
        raise ValueError("Short NV12 reference picture")
    y_size = WIDTH * HEIGHT
    planes = (frame[:y_size], frame[y_size::2], frame[y_size + 1::2])
    if [sha256(plane).hexdigest() for plane in planes] != [hashes[plane] for plane in "yuv"]:
        raise ValueError("NV12 reference plane hash mismatch")
    return planes


def select(source_root, output):
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix="avant-camera-", dir=output.parent) as directory:
        work = Path(directory) / "fixture"
        work.mkdir()
        units = []
        scenes = []
        with (work / "input.prores").open("wb") as stream, (work / "scaled.nv12").open("wb") as raster:
            for name in SCENES:
                source = source_root / f"fixture-{name}"
                manifest = json.loads((source / "manifest.json").read_text())
                input_path = source / "input.bin"
                scaled_path = source / "scaled.nv12"
                original = manifest["access_units"]
                if (manifest["input_codec"] != "prores" or digest(input_path) != manifest["input_sha256"]
                        or frame_count(scaled_path) != len(original) or len(original) <= INDICES[-1]):
                    raise ValueError(f"Inconsistent SCU200 fixture for {name}")
                packet_hash, raster_hash = sha256(), sha256()
                sizes = []
                with input_path.open("rb") as packets, scaled_path.open("rb") as frames:
                    for index in INDICES:
                        unit = original[index]
                        packets.seek(unit["offset"])
                        packet = packets.read(unit["size"])
                        frames.seek(index * FRAME_BYTES)
                        frame = frames.read(FRAME_BYTES)
                        if not packet or len(packet) != unit["size"]:
                            raise ValueError(f"Invalid ProRes packet for {name} picture {index}")
                        try:
                            checked_planes(frame, unit["scaled"])
                        except ValueError as error:
                            raise ValueError(f"Invalid reference for {name} picture {index}: {error}") from error
                        units.append(dict(unit, offset=stream.tell(), pts=len(units),
                                          source_scene=name, source_picture=index))
                        sizes.append(len(packet))
                        stream.write(packet)
                        raster.write(frame)
                        packet_hash.update(packet)
                        raster_hash.update(frame)
                scenes.append({"scene": name, "source_indices": INDICES, "packet_size_min": min(sizes),
                               "packet_size_max": max(sizes), "selected_prores_sha256": packet_hash.hexdigest(),
                               "reference_nv12_sha256": raster_hash.hexdigest()})
        result = {"schema": 1, "input_codec": "prores", "time_base": [1, 30], "scenes": scenes,
                  "input_sha256": digest(work / "input.prores"), "access_units": units}
        (work / "manifest.json").write_text(json.dumps(result, indent=2) + "\n")
        work.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path, help="SCU200 four-scene directory containing fixture-* folders")
    parser.add_argument("output", type=Path, help="new Avant fixture directory on the same host")
    args = parser.parse_args()
    select(args.source_root, args.output)


if __name__ == "__main__":
    main()
