#!/usr/bin/env python3
"""Generate deterministic XGMII captures and independent expected frames."""

import argparse
import json
from pathlib import Path
import random
import zlib


def ethernet_frame(port, sequence, length, rng):
    header = bytes.fromhex("02000000000102000000000088b5")
    payload_prefix = bytes([port]) + sequence.to_bytes(4, "big")
    body = header + payload_prefix + rng.randbytes(length - 4 - len(header) - len(payload_prefix))
    return body + zlib.crc32(body).to_bytes(4, "little")


class Source:
    def __init__(self, port):
        self.port = port
        self.rng = random.Random(0x5B23 + port)
        self.symbols = {}
        self.expected = []
        self.offered_bytes = 0
        self.lane_starts = {0: 0, 4: 0}
        self.sequence = 0
        self.fcs_errors = 0
        self.overflow = 0

    def burst(self, lengths, *, start_cycle, fault_at=None, drop_after=None):
        cursor = max(start_cycle * 8, max(self.symbols, default=-13) + 13)
        for index, length in enumerate(lengths):
            start_lane = (self.port + self.sequence) % 2 * 4
            cursor += (start_lane - cursor) % 8
            self.lane_starts[start_lane] += 1
            frame = ethernet_frame(self.port, self.sequence, length, self.rng)
            self.sequence += 1
            self.offered_bytes += len(frame)

            if index == fault_at:
                self.fcs_errors += 1
                wire_frame = frame[:19] + bytes([frame[19] ^ 0x80]) + frame[20:]
            elif drop_after is not None and index >= drop_after:
                self.overflow += 1
                wire_frame = frame
            else:
                self.expected.append(frame)
                wire_frame = frame

            preamble = b"\xfb" + b"\x55" * 6 + b"\xd5"
            for offset, byte in enumerate(preamble + wire_frame + b"\xfd"):
                self.symbols[cursor + offset] = (byte, offset in (0, len(preamble) + length))
            cursor += len(preamble) + length + 13

    def write(self, directory, cycles, stall, minimum_peak):
        with (directory / f"stimulus-{self.port}.txt").open("w") as stimulus:
            for cycle in range(cycles):
                symbols = [self.symbols.get(cycle * 8 + lane, (7, True)) for lane in range(8)]
                ctrl = sum(int(control) << lane for lane, (_, control) in enumerate(symbols))
                word = bytes(value for value, _ in symbols)
                print(f"{ctrl:02x} {word[::-1].hex()} {int(cycle not in stall)}", file=stimulus)

        with (directory / f"expected-{self.port}.txt").open("w") as expected:
            print(len(self.expected), self.fcs_errors, self.overflow, minimum_peak,
                  self.lane_starts[0], self.lane_starts[4], file=expected)
            for frame in self.expected:
                print(len(frame), frame[::-1].hex(), file=expected)

        active_cycles = max(self.symbols) // 8 - min(self.symbols) // 8 + 1
        return {
            "port": self.port, "offered_frames": self.sequence, "frame_bytes": self.offered_bytes,
            "active_cycles": active_cycles,
            "offered_mac_gbps": round(self.offered_bytes * 8 / (active_cycles * 6.4), 6),
            "consumer_stall_cycles": len(stall), "expected_delivered": len(self.expected),
            "expected_fcs_errors": self.fcs_errors, "expected_overflows": self.overflow,
        }


def generate(output, case):
    sources = Source(0), Source(1)
    if case == "lossless":
        sources[0].burst([64, 65, 127, 257, 96, 1518, 128, 67], start_cycle=0)
        sources[1].burst([79, 64, 111, 512, 64, 1433, 75, 69], start_cycle=2)
        stalls = range(4, 36), range(6, 38)
        minimum_peaks = 2, 2
    elif case == "fault":
        sources[0].burst([64, 65, 96, 127, 257, 1518, 71], start_cycle=0, fault_at=2)
        sources[1].burst([79, 64, 112, 512, 64, 1433, 75], start_cycle=2)
        stalls = range(0), range(0)
        minimum_peaks = 1, 1
    else:
        sources[0].burst([64, 68, 65, 72, 80, 96, 67, 73, 78], start_cycle=0, drop_after=4)
        sources[0].burst([64, 129, 251], start_cycle=150)
        sources[1].burst([79, 64, 111, 512, 64, 88, 75, 69, 128, 76, 160, 80], start_cycle=2)
        stalls = range(142), range(0)
        minimum_peaks = 4, 1

    directory = output / case
    directory.mkdir(parents=True, exist_ok=True)
    cycles = max(max(source.symbols) // 8 for source in sources) + 64
    summary = {
        "cycle_ns": 6.4,
        "cycles": cycles,
        "ports": [source.write(directory, cycles, stall, peak)
                  for source, stall, peak in zip(sources, stalls, minimum_peaks)],
    }
    (directory / "offered_load.json").write_text(json.dumps(summary, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    for case in ("lossless", "fault", "overload"):
        generate(output, case)


if __name__ == "__main__":
    main()
