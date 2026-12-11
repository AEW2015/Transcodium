#!/usr/bin/env python3
"""Estimate HEVC PCM writer service from an archived XSim trace and test packing."""
import argparse
import hashlib
import json
import re
from pathlib import Path


def repack(payload, width, output):
    # Model a byte range that starts at an aligned address.
    # The periodic sink stall holds the pending word and its mask.
    pending = None
    offset = cycles = stalls = 0
    while offset < len(payload):
        if pending is None:
            pending = payload[offset:offset + width]
        cycles += 1
        if cycles % 19 == 0:
            stalls += 1
            continue
        data = int.from_bytes(pending, "little")
        keep = (1 << len(pending)) - 1
        word = data.to_bytes(width, "little")
        output.extend(byte for lane, byte in enumerate(word) if keep & (1 << lane))
        offset += len(pending)
        pending = None
    return stalls


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("simulation_capture", type=Path)
    parser.add_argument("board_capture", type=Path)
    parser.add_argument("output_directory", type=Path)
    args = parser.parse_args()
    log = args.trace.read_text()
    phases = [int(n) for n in re.findall(r"encode_cycles=(\d+)", log)]
    sizes = [int(n) for n in re.findall(r"QUEUED_CDC_FRAME [^\n]* bytes=(\d+)", log)]
    control = args.board_capture.read_bytes()
    if len(phases) != 3 or len(sizes) != 3 or sum(sizes) != len(control):
        raise SystemExit("Trace and capture frame counts or lengths disagree")
    if control != args.simulation_capture.read_bytes():
        raise SystemExit("Board and simulation captures disagree")

    args.output_directory.mkdir(parents=True, exist_ok=True)
    results = {}
    picture_budget = 187_500_000 // 60
    for width in (1, 2, 4):
        projected = []
        offset = 0
        for cycles, size in zip(phases, sizes, strict=True):
            rebuilt = bytearray()
            stalls = repack(memoryview(control)[offset:offset + size], width, rebuilt)
            if rebuilt != control[offset:offset + size]:
                raise SystemExit("Packed bytes differ from board capture")
            # Keep all original non-emission cycles and charge additional stalls.
            projected.append(cycles - size + (size + width - 1) // width + stalls)
            offset += size
        results[width] = {
            "stress_cycles": projected,
            "worst_writer_only_fps": 187_500_000 / max(projected),
            "writer_budget_pass": max(projected) <= picture_budget,
        }

    # Produce four files with different source order for independent stock decode.
    frames = [control[sum(sizes[:i]):sum(sizes[:i + 1])] for i in range(3)]
    for stream, order in enumerate(((0, 1, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))):
        rebuilt = bytearray()
        for index in order:
            repack(memoryview(frames[index]), 4, rebuilt)
        if rebuilt != b"".join(frames[index] for index in order):
            raise SystemExit("Stream reconstruction or picture ordering failed")
        (args.output_directory / f"stream-{stream}.hevc").write_bytes(rebuilt)

    if results[1]["writer_budget_pass"] or not all(results[w]["writer_budget_pass"] for w in (2, 4)):
        raise SystemExit("Unexpected writer-budget result")
    result = {"control_sha256": hashlib.sha256(control).hexdigest(),
              "archived_encode_cycles": phases,
              "cycles_per_picture_per_engine": picture_budget, "widths": results}
    serialized = json.dumps(result, indent=2) + "\n"
    (args.output_directory / "width-results.json").write_text(serialized)
    print(serialized, end="")


if __name__ == "__main__":
    main()
