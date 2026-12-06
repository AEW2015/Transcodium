"""Reference frames for the 32x32 split-block 1080p encoder."""

import argparse
from functools import lru_cache
import json
import math
from pathlib import Path
import random

from spatial_model import INTRA, ROOT_CDF_BOUNDS, encode, inter_prefix, symbols

WIDTH, HEIGHT = 1920, 1080
COLUMNS, ROWS = WIDTH // 32, (HEIGHT + 31) // 32
LUMA = WIDTH * HEIGHT
FRAME_BYTES = LUMA * 3 // 2


@lru_cache(None)
def symbol_bits_eighths(command):
    """Upper-bound a symbol's cost across every normalized range."""
    fl, fh, symbol, maximum = command
    min_width, min_range = 1, 1
    for span in range(32768, 65536):
        top = ((span >> 8)*(fl >> 6) >> 1) + 4*(maximum-symbol+1)
        bottom = ((span >> 8)*(fh >> 6) >> 1) + 4*(maximum-symbol)
        width = (span if fl == 32768 else top) - bottom
        if width*min_range < min_width*span:
            min_width, min_range = width, span
    # ceil(8 * log2(min_range / min_width)), using exact integers.
    numerator, denominator = min_range**8, min_width**8
    return ((numerator-1)//denominator).bit_length()


def max_tile_bytes():
    # Each renormalization shift equals the symbol cost plus the log2
    # ratio of the next and previous normalized ranges. The ratios
    # telescope to under one extra bit. Allow termination and rounding.
    def max_plane(chroma, magnitude, inter=False):
        return max(sum(map(symbol_bits_eighths, symbols(level, ((l, 32), (a, 32)), chroma, inter)))
                   for level in range(-magnitude, magnitude+1)
                   for l in (-1, 0, 1) for a in (-1, 0, 1))

    prefix = sum(map(symbol_bits_eighths, INTRA))
    split = max(map(symbol_bits_eighths, ROOT_CDF_BOUNDS))
    y = max_plane(False, 660)
    uv = max_plane(True, 330)
    inter = max(sum(map(symbol_bits_eighths, inter_prefix(n))) for n in range(3))
    # Inter is permitted only when every target differs from LAST by at most 32.
    inter += max_plane(False, 83, True) + 2*max_plane(True, 41, True)
    eighths = COLUMNS*ROWS*max(prefix+y+2*uv, inter) + COLUMNS*ROWS//4*split
    return (eighths+63)//64 + 2


def flatten(colors):
    return b"".join(
        b"".join(
            b"".join(bytes([colors[y*COLUMNS+x][p]]) * (32 >> chroma) for x in range(COLUMNS))
            * min(32 >> chroma, (HEIGHT >> chroma) - y*(32 >> chroma))
            for y in range(ROWS)
        )
        for p, chroma in enumerate((0, 1, 1))
    )


def from_yuv(frame):
    uv = bytearray(LUMA//2)
    uv[0::2] = frame[LUMA:LUMA+LUMA//4]
    uv[1::2] = frame[LUMA+LUMA//4:]
    return frame[:LUMA] + uv


def means_of(nv12):
    colors = []
    for y in range(ROWS):
        active = min(32, HEIGHT-y*32)
        for x in range(COLUMNS):
            left = x*32
            y_start = y*32*WIDTH + left
            ysum = sum(sum(nv12[offset:offset+32])
                       for offset in range(y_start, y_start + active*WIDTH, WIDTH))
            uv_start = LUMA + y*16*WIDTH + left
            uv_rows = [nv12[offset:offset+32]
                       for offset in range(uv_start, uv_start + (active//2)*WIDTH, WIDTH)]
            ycount, uvcount = active*32, active*8
            colors.append(((ysum + ycount//2)//ycount,
                           (sum(sum(r[0::2]) for r in uv_rows)+uvcount//2)//uvcount,
                           (sum(sum(r[1::2]) for r in uv_rows)+uvcount//2)//uvcount))
    return colors


def samples(path):
    rng = random.Random(4684)
    colors = [[(17*x+11*y) % 256, (5*x+29*y+80) % 256, (19*x-3*y+128) % 256]
              for y in range(ROWS) for x in range(COLUMNS)]
    yield from_yuv(flatten(colors))
    colors = [[rng.randrange(256) for _ in range(3)] for _ in range(COLUMNS*ROWS)]
    yield from_yuv(flatten(colors))
    yield textured_frame(path)


def textured_frame(path):
    if path:
        frame = path.read_bytes()[:FRAME_BYTES]
        if len(frame) != FRAME_BYTES:
            raise ValueError("source missing a full 1920x1080 NV12 picture")
        return frame
    luma = bytes(28 + ((x + 3*y) // 5) % 192
                 for y in range(HEIGHT) for x in range(WIDTH))
    uv = bytes(72 + ((x + 2*y) // 10) % 112
               for y in range(HEIGHT//2) for x in range(WIDTH))
    return luma + uv


def inter_samples(source):
    anchor = textured_frame(source)
    delta = bytes(max(0, min(255, v + ((i//32 + i//WIDTH)%13)-6))
                  for i, v in enumerate(anchor))
    next_delta = bytes(max(0, min(255, v + ((i//128 + i//WIDTH)%11)-5))
                       for i, v in enumerate(delta))
    # Change only the U samples of the clipped lower-right block at the cut.
    cut = bytearray(next_delta)
    last_u = [i for y in range(HEIGHT//2-12, HEIGHT//2)
              for i in range(LUMA+y*WIDTH+WIDTH-32, LUMA+(y+1)*WIDTH, 2)]
    limit = 0 if sum(cut[i] for i in last_u) > 127*len(last_u) else 255
    for i in last_u:
        cut[i] = limit
    yield anchor, False
    yield delta, False
    yield next_delta, False
    yield bytes(cut), False
    yield bytes(cut), False
    yield bytes(cut), True


def main(path, source, inter, gop_fixture):
    bound = max_tile_bytes()
    if bound > 32768:
        raise ValueError(f"Tile bound of {bound} exceeds the encoder's 32 KiB buffer")
    print(f"HD_SPATIAL_TILE_BOUND bytes={bound}")
    path.mkdir(parents=True, exist_ok=True)
    reference = None
    records = []
    samples_with_controls = inter_samples(source) if gop_fixture else ((f, False) for f in samples(source))
    with (path/"input.nv12").open("wb") as raw, (path/"oracle.obu").open("wb") as output, \
            (path/"oracle.yuv").open("wb") as yuv, (path/"means.bin").open("wb") as recon, \
            (path/"modes.txt").open("w") as modes:
        for i, (frame, force_key) in enumerate(samples_with_controls):
            means = means_of(frame)
            use_inter = inter and not force_key and reference is not None and all(
                abs(a-b) <= 32 for new, old in zip(means, reference) for a, b in zip(new, old))
            packet, colors = encode(means, WIDTH, HEIGHT, reference if use_inter else None)
            expected = flatten(colors)
            if inter:
                key_packet, key_colors = encode(means, WIDTH, HEIGHT)
                key_pixels = flatten(key_colors)
                records.append(dict(frame=i, key=not use_inter, forced=force_key,
                                    mixed_bytes=len(packet), all_key_bytes=len(key_packet),
                                    mixed_luma_sse=sum((a-b)**2 for a, b in zip(frame[:LUMA], expected[:LUMA])),
                                    all_key_luma_sse=sum((a-b)**2 for a, b in zip(frame[:LUMA], key_pixels[:LUMA]))))
            raw.write(frame)
            output.write(packet)
            yuv.write(expected)
            recon.write(bytes(sum(colors, [])))
            reference = colors
            print(int(not use_inter), int(force_key), file=modes)
            print(f"HD_SPATIAL_MODEL frame={i} key={int(not use_inter)} bytes={len(packet)}")
    if inter:
        summary = dict(frames=records)
        for label in ("mixed", "all_key"):
            sse = sum(row[f"{label}_luma_sse"] for row in records)
            summary[f"{label}_bytes"] = sum(row[f"{label}_bytes"] for row in records)
            summary[f"{label}_luma_psnr_db"] = 10*math.log10(255**2 * len(records)*LUMA / sse)
        (path/"quality.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--inter", action="store_true")
    parser.add_argument("--gop-fixture", action="store_true")
    args = parser.parse_args()
    main(args.directory, args.source, args.inter, args.inter or args.gop_fixture)
