"""Pack the SCU200 AV1 replay inputs from stock-encoder command traces."""

import argparse
from collections import defaultdict
import itertools
import json
from pathlib import Path
import struct

def commands(path, lane):
    for line in path.read_text().splitlines():
        code = int(line, 16)
        low, high, tail = code >> 24, (code >> 8) & 65535, code & 255
        if not 0 <= high <= low <= 32768 or high == 32768 or (tail >> 4) > (tail & 15):
            raise ValueError(f"Invalid arithmetic command in {path}")
        yield (lane << 31) | ((low >> 6) << 17) | ((high >> 6) << 8) | tail


def make_packet(trace, frame, prefix, header, width, key):
    lanes = [list(commands(trace / f"frame-{frame}-tile-{lane}.hex", lane)) for lane in range(2)]
    if not 0 <= len(prefix) <= 32 or not 1 <= len(header) <= 32 or not 1 <= width <= 4:
        raise ValueError("Invalid replay header")
    if any(not lane for lane in lanes) or sum(map(len, lanes)) > 1048552:
        raise ValueError("Replay commands exceed input capacity")
    fields = len(prefix) | (len(header) << 8) | (width << 16) | (int(key) << 19)
    result = bytearray(struct.pack("<4sIII", b"AVR1", len(lanes[0]), len(lanes[1]), fields).ljust(32, b"\0"))
    result.extend(prefix.ljust(32, b"\0"))
    result.extend(header.ljust(32, b"\0"))
    for pair in itertools.zip_longest(*lanes):
        for word in pair:
            if word is not None:
                result.extend(struct.pack("<I", word))
    result.extend(b"\0" * (-len(result) % 32))
    return result


def frame_packets(data):
    if data[:4] != b"DKIF" or data[8:12] != b"AV01":
        raise ValueError("Expected an IVF stream containing AV1")
    offset, = struct.unpack_from("<H", data, 6)
    while offset < len(data):
        count, picture = struct.unpack_from("<IQ", data, offset)
        start = offset + 12
        offset = start + count
        if offset > len(data):
            raise ValueError("Truncated IVF packet")
        yield picture, data[start:offset]


def frame_payload(packet):
    offset = 0
    key = False
    while offset < len(packet):
        start = offset
        marker = packet[offset]
        if not marker & 2:
            raise ValueError("Expected an OBU size field")
        offset += 1 + bool(marker & 4)
        size = 0
        for shift in range(0, 56, 7):
            byte = packet[offset]
            offset += 1
            size |= (byte & 127) << shift
            if byte < 128:
                break
        kind = (marker >> 3) & 15
        key |= kind == 1
        if kind == 6:
            if marker != 0x32 or offset + size != len(packet):
                raise ValueError("Unexpected AV1 frame OBU layout")
            return packet[:start], packet[offset:], key
        offset += size
    raise ValueError("Missing AV1 frame OBU")


def tile_sizes(trace, name):
    sizes = defaultdict(list)
    for line in (trace / f"{name}.csv").read_text().splitlines():
        if line.startswith("TILE,"):
            _, picture, _, _, size = line.split(",")
            sizes[int(picture)].append(int(size))
    return sizes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, help="directory from the two-tile entropy replay")
    parser.add_argument("output", type=Path)
    parser.add_argument("--name", default="Boat", help="basename of the IVF file and tile meter CSV")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    sizes = tile_sizes(args.trace, args.name)
    fixture = []
    for frame, expected in frame_packets((args.trace / f"{args.name}.ivf").read_bytes()):
        if frame != len(fixture):
            raise ValueError("Expected consecutive display-order packets")
        prefix, payload, key = frame_payload(expected)
        first, second = sizes[frame]
        end = len(payload) - first - second
        widths = [width for width in range(1, 5)
                  if end > width and payload[end-width-1] == 0
                  and int.from_bytes(payload[end-width:end], "little") == first - 1]
        if len(widths) != 1:
            raise ValueError(f"Unexpected tile size field at frame {frame}")
        width, = widths
        header = payload[:end-width-1]
        packed = make_packet(args.trace, frame, prefix, header, width, key)
        (args.output / f"input-{frame}.bin").write_bytes(packed)
        (args.output / f"expected-{frame}.obu").write_bytes(expected)
        fixture.append(dict(input_bytes=len(packed), av1_bytes=len(expected), keyframe=key))
    (args.output / "replay.json").write_text(json.dumps(fixture, indent=2) + "\n")


if __name__ == "__main__":
    main()
