"""Emit framing fixtures, independent of the AV1 arithmetic coder."""

from argparse import ArgumentParser
from pathlib import Path

from grid_model import leb128


def write_fixtures(cases):
    files = {kind: bytearray() for kind in ("headers", "left", "right", "expected")}
    configuration = []
    for header, width, first, second in cases:
        body = header + b"\0" + (len(first) - 1).to_bytes(width, "little") + first + second
        packet = b"\x32" + leb128(len(body)) + body
        configuration.append(f"{len(header)} {width} {len(first)} {len(second)} {len(packet)}\n")
        for kind, content in zip(files, (header, first, second, packet), strict=True):
            files[kind].extend(content)
    Path("av1-packets.cfg").write_text("".join(configuration))
    for kind, content in files.items():
        Path(f"av1-packet-{kind}.hex").write_text("".join(f"{byte:02x}\n" for byte in content))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--adaptive-tile", action="store_true",
                        help="use the entropy oracle tile for both lanes")
    if parser.parse_args().adaptive_tile:
        tile = bytes.fromhex(Path("cdf-tile.hex").read_text())
        write_fixtures([(b"\x10", 2, tile, tile)])
        return
    write_fixtures([
        (b"\x10", 1, b"\xfe", b"\xff"),
        (bytes(5), 1, bytes(range(119)), b"\x55"),
        (bytes(5), 1, bytes(range(120)), b"\x55"),
        (bytes(range(19)), 2, b"\x32" * 8192, b"\x42" * 8169),
        (bytes(range(19)), 2, b"\x32" * 8192, b"\x42" * 8170),
        (bytes(range(12)), 3, b"\x81" * 72726, b"\xf8" * 52422),
    ])


if __name__ == "__main__":
    main()
