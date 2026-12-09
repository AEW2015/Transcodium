"""Generate independent arithmetic stream and frame-byte fixtures."""

from pathlib import Path
from random import Random
from model import cdf, range_bytes


def encode(name, count, seed):
    random = Random(seed)
    commands = bytes(random.randrange(16) for _ in range(count))
    bounds = tuple(2048 * (15 - n) for n in range(16))
    data = range_bytes(cdf(bounds, command) for command in commands)
    Path(f"{name}.symbols").write_bytes(commands)
    Path(f"{name}.tile").write_bytes(data)
    return data


def leb128(value):
    result = bytearray()
    while value >= 128:
        result.append(128 | (value & 127))
        value >>= 7
    result.append(value)
    return bytes(result)


def main():
    left = encode("tile-0", 185_000, 7101)
    right = encode("tile-1", 144_000, 7102)
    overflow = encode("tile-2", 278_000, 7103)
    restart = encode("restart", 64, 7104)
    assert 91_814 < len(left) < 131_072 and 65_536 < len(right) < 131_072
    assert len(overflow) > 131_072
    for tile in (left, right):
        assert tile[:8] != tile[65_536:65_544]

    # Render 1920x1080, code 1920x1088, Q96 key header from the independently
    # validated full-picture fixture, excluding the original tile payload.
    prefix = bytes.fromhex("12000a0b00000042abbfc3f0000020")
    header = bytes.fromhex("120efe086f47fe9800000040")
    payload = header + b"\0" + (len(left) - 1).to_bytes(3, "little") + left + right
    reference = prefix + b"\x32" + leb128(len(payload)) + payload
    assert len(reference) <= 192 * 1024
    Path("golden.obu").write_bytes(reference)
    Path("sizes.txt").write_text(f"{len(left)} {len(right)} {len(restart)} {len(reference)}\n")
    print(f"AV1_TILE_CAPACITY_VECTORS left={len(left)} right={len(right)} "
          f"overflow_unbounded={len(overflow)} restart={len(restart)} obu={len(reference)}")


if __name__ == "__main__":
    main()
