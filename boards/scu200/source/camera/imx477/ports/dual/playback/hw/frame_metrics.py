#!/usr/bin/env python3
"""Export a paired CSV from recorded SCU200 replay flights or a single prefix.

Frame numbers start at zero. sensor_id and ticks are the hardware footer values.
The interval ends at the current start. An extended interval is a start gap over
6,250,000 clocks. Missing IDs indicate a discontinuity, so the export fails on
one. A late start alone does not establish a dropped picture. First/last byte
times run from the first planar word. Host enqueue-to-reap time overlaps both.
Packet bytes include native headers. Event/Pilot labels come from the fixed
footer ID. Blank VMAF fields mean score.py has not published results.json.
"""
import argparse
import csv
import re
from pathlib import Path

from compare import CODECS, INFO, PERIOD, SOURCE, TICKS, check, load, recording
from drone_profiles import FIXED, LABELS
from score import _inspect, _quality


def streams(folder, capture, scored):
    """Use the full comparison validator when possible. Also allow prefixes."""
    clip, n = capture['scene'], capture['count']
    if scored and capture['full_clip']:
        return recording(folder, clip, capture['profile'])[0]

    rows = capture['rows']
    if scored:
        result = load(folder/'results.json')
        check(all(result[k] == v for k, v in capture.items() if k not in (*CODECS, 'rows')),
              f'Mismatched scoring metadata in {folder}')
    for tag in CODECS:
        packets = _inspect(folder/f'{tag}.ivf', tag, rows[tag], n)
        if scored:
            scores = folder/tag/'scores.json'
            check(all(result[tag][k] == v for data in (packets, _quality(scores, n))
                      for k, v in data.items()), f'Mismatched {tag} scores in {folder}')
            for r, sample in zip(rows[tag], load(scores)['frames'], strict=True):
                r['vmaf'] = sample['metrics']['vmaf']
    return rows


def frames(folder, *, clip=None, expect_profile=None, require_scores=False):
    capture = load(folder/'capture.json')
    profile, n = capture['profile'], capture['count']
    name = capture['scene']
    check(capture['format'] == 'CPR8' and capture['source'] == SOURCE and
          profile in LABELS and (expect_profile is None or profile == expect_profile) and
          name in INFO and (clip is None or name == clip) and capture['clock_hz'] == TICKS and
          0 < n == capture['verified_frames'] == capture['transport']['frames'] <= INFO[name]['frames']
          and capture['full_clip'] == (n == INFO[name]['frames']),
          f'Unexpected hardware capture or profile in {folder}')
    scored = (folder/'results.json').is_file()
    check(scored or not require_scores, f'No published scores in {folder}')
    rows = streams(folder, capture, scored)
    fields = ('raw_sha256', 'sensor_id', 'profile', 'ticks', 'enqueue_to_reap_ms', 'dma_result_bytes')
    previous = None
    late = 0
    for i, (a, b) in enumerate(zip(rows['AV01'], rows['AV02'], strict=True)):
        check(a['profile'] == profile and all(a[k] == b[k] for k in fields) and
              re.fullmatch('[0-9a-f]{64}', a['raw_sha256']) and
              0 < a['enqueue_to_reap_ms'] < float('inf') and
              isinstance(a['ticks'], int) and a['ticks'] >= 0,
              f'Unpaired hardware footer in {name} frame {i}')
        check(a['sensor_id'] == i+1, f'Missing or out-of-order ID in {name} frame {i}')
        gap = None if previous is None else a['ticks'] - previous
        check(gap is None or gap >= PERIOD, f'Invalid start interval in {name} frame {i}')
        previous = a['ticks']
        late += int(gap is not None and gap > PERIOD)
        row = dict(clip=name, frame=i, profile_id=hex(profile), sensor_id=a['sensor_id'],
                   ticks=a['ticks'], interval_ms=None if gap is None else round(gap*1000/TICKS, 6),
                   extended=None if gap is None else int(gap > PERIOD),
                   enqueue_to_reap_ms=a['enqueue_to_reap_ms'], raw_sha256=a['raw_sha256'])
        for lane, r, mode in (('av1', a, 'Event'), ('av2', b, 'Pilot')):
            row[lane+'_mode'] = mode if profile == FIXED else None
            row[lane+'_type'] = 'key' if r['key'] else 'inter'
            row[lane+'_packet_bytes'] = r['packet_bytes']
            for point in ('first', 'last'):
                row[f'{lane}_{point}_byte_ms'] = round(r[point+'_cycles']*1000/TICKS, 6)
            row[lane+'_vmaf'] = r['vmaf'] if scored else None
        yield row
    check(late == capture['extended_periods'], f'Inconsistent extended interval count in {folder}')


def export(base, output, clips=None, **options):
    if (base/'capture.json').is_file():
        check(clips is None, 'Use --clips with a parent directory of flights')
        rows = list(frames(base, **options))
    else:
        names = list(INFO if clips is None else clips)
        check(names and len(set(names)) == len(names), 'Specify each flight once')
        rows = [r for name in names for r in frames(base/name, clip=name, **options)]
    # Validate every input before creating a new file.
    with output.open('x', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('base', type=Path, help='flights directory or a single capture directory')
    p.add_argument('output', type=Path, help='new CSV file')
    p.add_argument('--clips', nargs='+', choices=INFO)
    p.add_argument('--expect-profile', type=lambda s: int(s, 0), choices=LABELS)
    p.add_argument('--require-scores', action='store_true')
    args = p.parse_args()
    count = export(**vars(args))
    print(f'Wrote {count} verified pairs to {args.output}')
