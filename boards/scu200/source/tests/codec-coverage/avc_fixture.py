"""Independent diagnostic AVC Annex B fixture and macroblock layout helpers."""

import argparse
from pathlib import Path

WIDTH, HEIGHT = 1920, 1080
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2
COLUMNS, ROWS = WIDTH // 16, (HEIGHT + 15) // 16
START = b"\x00\x00\x00\x01"


def ue(value):
    bits = f"{value + 1:b}"
    return "0" * (len(bits) - 1) + bits


def packed(bits):
    padded = bits + "0" * (-len(bits) % 8)
    return bytes(int(padded[i:i + 8], 2) for i in range(0, len(padded), 8))


def escape(payload):
    zeros = 0
    escaped = bytearray()
    for value in payload:
        if zeros == 2 and value < 4:
            escaped.append(3)
            zeros = 0
        escaped.append(value)
        zeros = zeros + 1 if value == 0 else 0
    return escaped


def headers():
    # Baseline, picture order count type 2, progressive, implicit 4:2:0.
    sps = "1" + ue(0) + ue(2) + ue(0) + "0" + ue(COLUMNS - 1) + ue(ROWS - 1)
    sps += "11" + "1" + ue(0) * 3 + ue((ROWS * 16 - HEIGHT) // 2) + "01"
    pps = ue(0) * 2 + "00" + ue(0) * 3 + "000" + ue(0) * 3 + "1001"
    # IDR I slice, four frame_num bits, idr_pic_id 0, no filter.
    slice_header = ue(0) + ue(2) + ue(0) + "0000" + ue(0) + "00" + ue(0) + ue(1)
    return (START + b"\x67" + escape(b"\x42\x00\x34" + packed(sps)) +
            START + b"\x68" + escape(packed(pps)) + START + b"\x65", slice_header)


def to_blocks(frame):
    y_size = WIDTH * HEIGHT
    for by in range(ROWS):
        for bx in range(COLUMNS):
            for dy in range(16):
                offset = min(HEIGHT - 1, by * 16 + dy) * WIDTH + bx * 16
                yield from frame[offset:offset + 16]
            for channel in range(2):
                for dy in range(8):
                    offset = y_size + min(HEIGHT // 2 - 1, by * 8 + dy) * WIDTH + bx * 16 + channel
                    yield from frame[offset:offset + 16:2]


def from_blocks(blocks):
    y_size = WIDTH * HEIGHT
    frame = bytearray(FRAME_BYTES)
    offset = 0
    for by in range(ROWS):
        for bx in range(COLUMNS):
            for dy in range(16):
                row = by * 16 + dy
                if row < HEIGHT:
                    target = row * WIDTH + bx * 16
                    frame[target:target + 16] = blocks[offset:offset + 16]
                offset += 16
            for channel in range(2):
                for dy in range(8):
                    row = by * 8 + dy
                    if row < HEIGHT // 2:
                        target = y_size + row * WIDTH + bx * 16 + channel
                        frame[target:target + 16:2] = blocks[offset:offset + 8]
                    offset += 8
    return frame


def frames(path, size):
    with path.open("rb") as stream:
        while data := stream.read(size):
            if len(data) != size:
                raise ValueError(f"Short frame in {path}")
            yield data


def generate(source, output):
    prefix, slice_header = headers()
    marker = packed(ue(25))
    with (output / "reference.h264").open("wb") as avc, (output / "input.pcm").open("wb") as pcm:
        for number, frame in enumerate(frames(source, FRAME_BYTES)):
            blocks = bytes(to_blocks(frame))
            pcm.write(blocks)
            # Alternate idr_pic_id to delimit adjacent IDRs with identical frame_num.
            idr_prefix = slice_header if number % 2 == 0 else slice_header[:9] + ue(1) + slice_header[10:]
            first_marker = packed(idr_prefix + ue(25))
            payload = first_marker + marker.join(blocks[i:i + 384] for i in range(0, len(blocks), 384)) + b"\x80"
            (output / f"packet-{number:02d}.h264").write_bytes(prefix + escape(payload))
            avc.write(prefix + escape(payload))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("generate", "raster"))
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.mode == "generate":
        generate(args.source, args.output)
    else:
        with args.output.open("wb") as out:
            for blocks in frames(args.source, COLUMNS * ROWS * 384):
                out.write(from_blocks(blocks))


if __name__ == "__main__":
    main()
