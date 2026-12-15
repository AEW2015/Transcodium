#!/usr/bin/env python3
"""Check a streaming paired-capture evidence JSONL without retaining raw frames."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

RAW_BYTES = 1920 * 1088 * 3 // 2
FAIL_COUNTERS = ('capture_drops', 'dma_drops', 'pairing_drops', 'raw_overflows')


def validate(path, mode):
    errors, count, raw_bytes, av1_bytes = [], 0, 0, 0
    previous_id = previous_time = epoch = None
    start = end = None
    max_sensor_gap_ns = 0
    first_raw = first_av1 = 0
    summary = None
    with open(path, encoding='utf-8') as stream:
        for line_no, line in enumerate(stream, 1):
            try:
                item = json.loads(line)
                kind = item['type']
                if summary is not None:
                    raise ValueError('record after summary')
                if kind == 'summary':
                    summary = item
                    continue
                if kind != 'pair':
                    raise ValueError('unknown record type')
                frame = int(item['sensor_frame_id'])
                raw_id, av1_id = int(item['raw_frame_id']), int(item['av1_frame_id'])
                timestamp = int(item['capture_timestamp_ns'])
                e = int(item['epoch'])
                if frame < 0 or timestamp < 0 or e < 0:
                    raise ValueError('negative ID, timestamp, or epoch')
                if raw_id != frame or av1_id != frame:
                    errors.append(f'line {line_no}: mismatched IDs')
                if previous_id is not None and (e != epoch or frame != previous_id + 1):
                    errors.append(f'line {line_no}: sensor ID gap, duplicate, reorder, or epoch change ({epoch}:{previous_id} -> {e}:{frame})')
                if previous_time is not None:
                    gap = timestamp - previous_time
                    if gap <= 0:
                        errors.append(f'line {line_no}: non-increasing timestamp')
                    max_sensor_gap_ns = max(max_sensor_gap_ns, gap)
                if int(item['raw_bytes']) != RAW_BYTES or item['raw_complete'] is not True:
                    errors.append(f'line {line_no}: incomplete raw frame')
                if int(item['av1_bytes']) <= 0 or item['av1_complete'] is not True or item['decoded'] is not True:
                    errors.append(f'line {line_no}: incomplete AV1 or decode')
                if (int(item['width']), int(item['height']), int(item['coded_height'])) != (1920, 1080, 1088):
                    errors.append(f'line {line_no}: unexpected geometry')
                if count == 0:
                    first_raw, first_av1 = int(item['raw_bytes']), int(item['av1_bytes'])
                raw_bytes += int(item['raw_bytes'])
                av1_bytes += int(item['av1_bytes'])
                previous_id, previous_time, epoch = frame, timestamp, e
                start = timestamp if start is None else start
                end = timestamp
                count += 1
            except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                errors.append(f'line {line_no}: {exc}')
    if summary is None:
        errors.append('missing summary')
        summary = {}
    for key in FAIL_COUNTERS:
        try:
            if int(summary[key]) != 0:
                errors.append(f'{key} is nonzero')
        except (KeyError, ValueError, TypeError):
            errors.append(f'missing or invalid {key}')
    for key in ('preview_drops', 'queue_high_water', 'queue_capacity'):
        try:
            if int(summary[key]) < 0:
                raise ValueError('negative')
        except (KeyError, ValueError, TypeError):
            errors.append(f'missing or invalid {key}')
    if isinstance(summary.get('queue_high_water'), int) and isinstance(summary.get('queue_capacity'), int):
        if summary['queue_capacity'] <= 0 or summary['queue_high_water'] > summary['queue_capacity']:
            errors.append('invalid queue occupancy')
    elapsed = (end - start) / 1e9 if count > 1 else 0
    fps = (count - 1) / elapsed if elapsed > 0 else 0
    minimum = {'smoke': 120, 'minute': 1800, 'long': 1}[mode]
    if count < minimum:
        errors.append(f'only {count} pairs; need {minimum}')
    if mode == 'long' and elapsed < 1200:
        errors.append(f'long-run elapsed {elapsed:.3f}s is below 1200s')
    if mode != 'smoke' and fps < 29.9:
        errors.append(f'cadence {fps:.4f} fps is below 29.9')
    if mode != 'smoke' and max_sensor_gap_ns > 50_000_000:
        errors.append(f'sensor timestamp gap {max_sensor_gap_ns / 1e6:.3f} ms exceeds 1.5 frame periods')
    # Payload rate is measured over first-to-last sensor time; exclude first frame
    # to avoid overstating a short window.
    return {'pass': not errors, 'pairs': count, 'elapsed_s': elapsed, 'fps': fps,
            'max_sensor_gap_ms': max_sensor_gap_ns / 1e6,
            'raw_payload_bytes': raw_bytes, 'av1_payload_bytes': av1_bytes,
            'raw_bytes_per_s': (raw_bytes - first_raw) / elapsed if elapsed else 0,
            'av1_bytes_per_s': (av1_bytes - first_av1) / elapsed if elapsed else 0,
            'preview_drops': summary.get('preview_drops'), 'errors': errors}


def q80(path):
    # A full 20-minute recording produces several GB of verbose trace output.
    count = 0
    first_wrong = None
    pattern = re.compile(rb'base_q_idx\s+\d+\s*=\s*(\d+)')
    with subprocess.Popen(['ffmpeg', '-nostdin', '-nostats', '-v', 'verbose', '-i', str(path),
                           '-map', '0:v:0', '-c:v', 'copy', '-bsf:v', 'trace_headers', '-f', 'null', '-'],
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as p:
        for line in p.stderr:
            if b'base_q_idx' not in line:
                continue
            for match in pattern.finditer(line):
                value = int(match[1])
                if value != 80 and first_wrong is None:
                    first_wrong = (count, value)
                count += 1
    if p.returncode or not count or first_wrong is not None:
        raise ValueError(f'header check failed: ffmpeg={p.returncode}, count={count}, first wrong={first_wrong}')
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('jsonl', type=Path)
    parser.add_argument('--mode', choices=('smoke', 'minute', 'long'), required=True)
    parser.add_argument('--av1', type=Path, help='sample to inspect using ffmpeg trace_headers')
    args = parser.parse_args()
    result = validate(args.jsonl, args.mode)
    if args.av1:
        try:
            result['q80_headers'] = q80(args.av1)
        except (ValueError, OSError) as exc:
            result['errors'].append(str(exc))
            result['pass'] = False
    print(json.dumps(result, indent=2))
    return 0 if result['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
