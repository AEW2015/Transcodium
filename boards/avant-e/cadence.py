#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Pace the Avant-E fixture and verify every returned access unit."""

import argparse
import csv
import json
import math
from pathlib import Path
import struct
import time

from demo import FOOTER, RESPONSE_BYTES, fixture_pictures, picture_request, transact, validate_picture, wait_for_ddr


def percentile(values, fraction):
    return sorted(values)[math.ceil(len(values) * fraction) - 1]



def transport_control(backend, device, requests):
    """Measure the same FT601 transfers with codec work suppressed."""
    index, request, expected = requests[0]
    standalone = transact(backend, device, b"HEVC" + request[4:], RESPONSE_BYTES)
    validate_picture(standalone, index, expected)
    timings = []
    for sequence in range(30):
        index, request, _ = requests[sequence % len(requests)]
        phases = []
        discarded = transact(backend, device, b"GOP+" + request[4:], RESPONSE_BYTES, phase_times=phases)
        if FOOTER.unpack_from(discarded, RESPONSE_BYTES - FOOTER.size) != (b"TCV1", 0xe6, 0):
            raise RuntimeError("transport control unexpectedly reached the codec")
        timings.append((index, phases))
    for kind in ("IDR", "P"):
        samples = [phases for index, phases in timings if (index % 3 == 0) == (kind == "IDR")]
        print(json.dumps({"transport_control": kind, "pictures": len(samples),
                          "d3xx_write_p50_ms": round(percentile([phase[0] for phase in samples], .5) / 1e6, 3),
                          "d3xx_read_p50_ms": round(percentile([phase[1] for phase in samples], .5) / 1e6, 3),
                          "roundtrip_p99_ms": round(percentile([sum(phase) for phase in samples], .99) / 1e6, 3)}))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--count", type=int, default=600)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--serial", default="000000000001")
    parser.add_argument("--gop", action="store_true", help="exercise the LPDDR4-backed IDR/P/P fixture")
    parser.add_argument("--write-beats", type=int, choices=[1, 4],
                        help="select and profile an instrumented GOP image")
    parser.add_argument("--unpaced", action="store_true")
    args = parser.parse_args()
    if args.count < 2 or args.fps <= 0:
        parser.error("supply at least two pictures and a positive frame rate")
    if args.write_beats and not args.gop:
        parser.error("--write-beats requires --gop")

    from ft601_transport.backend import D3XXBackend
    from ft601_transport.session import Session

    requests = [(index, picture_request(index, payload, gop=args.gop), expected)
                for index, payload, expected, _ in fixture_pictures(idr_only=not args.gop)]

    clock = time.monotonic_ns
    interval = 1_000_000_000 / args.fps
    backend = D3XXBackend()
    session = Session(backend, expected_identity=args.serial)
    completions, latencies, deadline_misses = [], [], []
    total_bytes = 0
    with args.csv.open("x", newline="") as output:
        rows = csv.writer(output)
        header = ["sequence", "fixture", "release_ns", "submit_ns", "completion_ns",
                  "deadline_ns", "output_bytes", "deadline_met"]
        if args.write_beats:
            header += ["d3xx_write_ns", "d3xx_read_ns", "codec_cycles", "reference_wait_cycles",
                       "write_wait_cycles", "final_axi_drain_cycles", "write_bursts"]
        rows.writerow(header)
        session.open()
        try:
            if transact(backend, session.device, b"ECHOAVNT", 4) != b"AVNT":
                raise RuntimeError("image echo failed")
            if args.gop:
                wait_for_ddr(backend, session.device)
            if args.write_beats:
                mode = int(args.write_beats == 4)
                answer = transact(backend, session.device, struct.pack("<4sI", b"BURS", mode), 4)
                if struct.unpack("<I", answer)[0] != (0x42555200 | mode):
                    raise RuntimeError("burst mode was not acknowledged")
                transport_control(backend, session.device, requests)
            origin = clock()
            for sequence in range(args.count):
                index, request, expected = requests[sequence % len(requests)]
                release = origin + round(sequence * interval)
                deadline = origin + round((sequence + 1) * interval)
                if not args.unpaced:
                    remaining = release - clock()
                    if remaining > 0:
                        time.sleep(remaining / 1_000_000_000)
                submitted = clock()
                if args.unpaced:
                    release = submitted
                phase_times = [] if args.write_beats else None
                reply = transact(backend, session.device, request, RESPONSE_BYTES, phase_times=phase_times)
                completed = clock()
                length = len(validate_picture(reply, index, expected))
                total_bytes += length
                latencies.append((completed - submitted) / 1_000_000)
                completions.append(completed)
                lateness = completed - deadline
                if not args.unpaced and lateness > 0:
                    deadline_misses.append(lateness)
                row = [sequence, index, release - origin, submitted - origin, completed - origin,
                       None if args.unpaced else deadline - origin, length,
                       None if args.unpaced else lateness <= 0]
                if args.write_beats:
                    magic, *counters = struct.unpack_from("<4s5I", reply, RESPONSE_BYTES - 36)
                    expected_bursts = 3840 * 2160 * 3 // 2 // 32 // args.write_beats
                    if magic != b"PRF1" or counters[-1] != expected_bursts:
                        raise RuntimeError(f"picture {sequence} invalid AXI profile or write-burst count")
                    row += phase_times + counters
                rows.writerow(row)
        finally:
            session.close()

    warmup = min(29, len(completions) - 2)
    print(json.dumps({
        "pictures": len(completions), "matched_bytes": total_bytes,
        "steady_fps": round((len(completions) - 1 - warmup) * 1e9 /
                            (completions[-1] - completions[warmup]), 5),
        "warmup_completions_excluded_from_fps": warmup,
        "target_fps": None if args.unpaced else args.fps,
        "missed_deadlines": None if args.unpaced else len(deadline_misses),
        "max_late_ms": None if args.unpaced else round(max(deadline_misses, default=0) / 1e6, 3),
        "roundtrip_ms": {"p50": round(percentile(latencies, .5), 3),
                         "p99": round(percentile(latencies, .99), 3), "max": round(max(latencies), 3)},
    }))


if __name__ == "__main__":
    main()
