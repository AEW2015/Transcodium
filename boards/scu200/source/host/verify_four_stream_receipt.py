#!/usr/bin/env python3
"""Check the per-picture portion of a four-stream paced replay receipt.

Input is the verification.json produced by replay_av1.py (or a future HEVC
producer with the same fields). This checks host-visible results only; it is
not a board acceptance, quality, queue occupancy, or timing sign-off.
"""
import argparse
import json
import math
from pathlib import Path


def verify(rows):
    errors = []
    streams = [[] for _ in range(4)]
    if not isinstance(rows, list):
        raise ValueError('receipt must be a JSON array')
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or type(row.get('stream')) is not int or row['stream'] not in range(4):
            errors.append(f'row {index}: invalid stream')
            continue
        stream = row['stream']
        frame, completed, latency = (row.get(k) for k in ('frame', 'completed_ns', 'release_to_reap_ms'))
        if (type(frame) is not int or frame < 0 or type(completed) is not int or completed < 0 or
                type(latency) not in (int, float) or not math.isfinite(latency) or latency < 0):
            errors.append(f'row {index}: invalid frame, completion time, or latency')
            continue
        streams[stream].append((frame, completed, latency))
    summary = []
    for stream, records in enumerate(streams):
        if not records:
            errors.append(f'stream {stream}: no valid results')
            continue
        frames = [r[0] for r in records]
        if any(b != a + 1 for a, b in zip(frames, frames[1:])):
            errors.append(f'stream {stream}: missing, duplicate, or reordered frame')
        if any(b[1] <= a[1] for a, b in zip(records, records[1:])):
            errors.append(f'stream {stream}: completion times are not increasing')
        if len(records) < 9000:
            errors.append(f'stream {stream}: fewer than 9000 results')
        # A 9000-picture 30 fps schedule spans 8999 intervals; the producer
        # must supply the separately measured 300-second offer duration.
        misses = sum(r[2] > 100 for r in records)
        if misses:
            errors.append(f'stream {stream}: {misses} deadline misses')
        summary.append({'stream': stream, 'frames': len(records), 'first_frame': frames[0],
                        'last_frame': frames[-1], 'peak_latency_ms': max(r[2] for r in records),
                        'deadline_misses_100ms': misses})
    return {'picture_checks_pass': not errors, 'errors': errors, 'streams': summary,
            'not_checked': ['300-second offered duration and 30 fps cadence', 'input and output identity',
                            'epochs, reset and cancellation', 'overflow and queue growth',
                            'independent decoding, bitrate and quality', 'PDI, clocks and timing sign-off']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('receipt', type=Path)
    args = parser.parse_args()
    try:
        result = verify(json.loads(args.receipt.read_text()))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 0 if result['picture_checks_pass'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
