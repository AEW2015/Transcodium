"""Recreate the three-packet SCU200 ProRes to H.264 I_PCM viewport fixture."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

from avc_fixture import START, escape, packed, ue

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prepare_prores_quality import prepare


WIDTH, HEIGHT, X, Y = 128, 64, 864, 480
SOURCE_WIDTH, SOURCE_HEIGHT = 1920, 1080
FRAMES = 3


def crop_viewport(picture):
    offset = 0
    for scale in (1, 2, 2):
        stride = SOURCE_WIDTH // scale
        for row in range(Y // scale, (Y + HEIGHT) // scale):
            start = offset + row * stride + X // scale
            yield picture[start:start + WIDTH // scale]
        offset += stride * (SOURCE_HEIGHT // scale)


def macroblocks(viewport):
    for block_y in range(HEIGHT // 16):
        for block_x in range(WIDTH // 16):
            offset = 0
            block = bytearray()
            for scale in (1, 2, 2):
                stride, size = WIDTH // scale, 16 // scale
                for row in range(block_y * size, (block_y + 1) * size):
                    start = offset + row * stride + block_x * size
                    block.extend(viewport[start:start + size])
                offset += stride * (HEIGHT // scale)
            yield block


def build_fixture(movie, out):
    out.mkdir(parents=True)
    prepared = out / "source"
    prepare(movie, prepared, FRAMES)

    sps = "1" + ue(0) + ue(2) + ue(0) + "0" + ue(WIDTH // 16 - 1) + ue(HEIGHT // 16 - 1) + "11001"
    pps = ue(0) * 2 + "00" + ue(0) * 3 + "000" + ue(0) * 3 + "1001"
    prefix = START + b"\x67" + escape(b"\x42\x00\x1e" + packed(sps))
    prefix += START + b"\x68" + escape(packed(pps)) + START + b"\x65"
    marker = packed(ue(25))
    source_size = SOURCE_WIDTH * SOURCE_HEIGHT * 3 // 2
    units, output_sizes = [], []
    input_hash, output_hash = hashlib.sha256(), hashlib.sha256()
    with ((prepared / "reference.i420").open("rb") as pictures,
          (out / "input.icpf").open("wb") as payload,
          (out / "viewport.i420").open("wb") as raster,
          (out / "reference.h264").open("wb") as stream):
        for index in range(FRAMES):
            data = (prepared / f"packet-{index}.icpf").read_bytes()
            units.append({"offset": payload.tell(), "size": len(data), "pts": index})
            input_hash.update(data)
            payload.write(data)
            picture = pictures.read(source_size)
            if len(picture) != source_size:
                raise ValueError("Missing independent scaled ProRes reference picture")
            viewport = b"".join(crop_viewport(picture))
            raster.write(viewport)
            header = ue(0) + ue(2) + ue(0) + "0000" + ue(index % 2) + "00" + ue(0) + ue(1)
            access_unit = prefix + escape(packed(header + ue(25)) +
                                          marker.join(macroblocks(viewport)) + b"\x80")
            stream.write(access_unit)
            output_hash.update(access_unit)
            output_sizes.append(len(access_unit))

    manifest = {
        "input_codec": "prores", "output_codec": "h264", "time_base": [1, 30],
        "input_sha256": input_hash.hexdigest(), "access_units": units,
        "expected_output_bytes": output_sizes, "expected_output_sha256": output_hash.hexdigest(),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("movie", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build_fixture(args.movie, args.output)
