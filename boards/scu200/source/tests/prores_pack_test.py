"""Compare live ProRes packing with the independent replay fixture generator."""

import ctypes
from pathlib import Path
import sys

from prores_interleaved import stripe_pair

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "host"))
from capture import load_pair_packer


def check(library):
    pack = load_pair_packer(library)
    capacity = 4 * 1024 * 1024
    destination = ctypes.create_string_buffer(capacity)
    first_pattern = bytes(range(256)) * 8192
    second_pattern = first_pattern[::-1]
    sizes = ((8, 8), (31, 32), (33, 63), (64, 201), (299, 65), (2097121, 2097088))
    for first_size, second_size in sizes:
        first = first_pattern[:first_size]
        second = second_pattern[:second_size]
        packet = first + bytes(-len(first) % 32) + second
        expected = stripe_pair(first, second, weighted=True)
        length = pack(destination, capacity, packet, len(packet), first_size, second_size)
        if length != len(expected) or ctypes.string_at(destination, length) != expected:
            raise ValueError(f"live stripes differ for pictures of {first_size} and {second_size} bytes")
        if pack(destination, length - 1, packet, len(packet), first_size, second_size):
            raise ValueError("packed into a short destination")
        if pack(destination, capacity, packet, len(packet) - 1, first_size, second_size):
            raise ValueError("accepted a truncated source pair")
    too_large = first_pattern + second_pattern
    if pack(destination, capacity, too_large, len(too_large), len(first_pattern), len(second_pattern)):
        raise ValueError("accepted a pair larger than the SCU200 input slot")
    print(f"PRORES_LIVE_PACK_PASS cases={len(sizes)}")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
