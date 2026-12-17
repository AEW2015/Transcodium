#!/usr/bin/env python3
"""Export full-flight metrics and the preselected motion windows after scoring."""
import argparse
import csv
from hashlib import file_digest
from itertools import accumulate
import json
from math import ceil
from pathlib import Path
from statistics import fmean

from drone_profiles import LABELS
from review import CODECS, INFO, MANIFEST


def metrics(folder):
    capture = json.loads((folder/'capture.json').read_text())
    scores = json.loads((folder/'results.json').read_text())
    scene, n = capture['scene'], capture['count']
    if (capture['source'] != 'SCU200 yuy8 LPDDR5 replay' or capture['profile'] not in LABELS
            or n != INFO[scene]['frames'] or capture['verified_frames'] != n
            or not capture['full_clip'] or not scores['full_clip']
            or any(capture[k] != scores[k] for k in ('source', 'scene', 'count', 'profile', 'transport'))):
        raise ValueError(f'Expected complete yuy8 capture and scores in {folder}')
    spans = [('full', 0, n)] + [
        (label, test['start'], test['frames']) for label, test in MANIFEST['tests'].items()
        if test['clip'] == scene]
    for key in CODECS:
        rows = capture['rows'][key]
        frames = json.loads((folder/key/'scores.json').read_text())['frames']
        with (folder/f'{key}.ivf').open('rb') as f:
            stream_hash = file_digest(f, 'sha256').hexdigest()
        if (len(rows) != n or len(frames) != n
                or scores[key]['reference_sha256'] != INFO[scene]['padded']
                or scores[key]['visible_sha256'] != INFO[scene]['i420']
                or stream_hash != scores[key]['ivf_sha256']
                or any(r['profile'] != capture['profile'] or r['sensor_id'] != i+1 or frames[i]['frameNum'] != i
                       or r['raw_sha256'] != capture['rows']['AV01'][i]['raw_sha256']
                       for i, r in enumerate(rows))):
            raise ValueError(f'Unmatched footage or packet/score count in {folder}/{key}')
        for label, start, count in spans:
            part = rows[start:start+count]
            v = [f['metrics']['vmaf'] for f in frames[start:start+count]]
            raw_sizes = [r['packet_bytes'] for r in part]
            total = list(accumulate(raw_sizes, initial=0))
            rolling = [(b-a)*8e-6 for a,b in zip(total, total[30:])]
            peak_start = rolling.index(max(rolling))
            host = sorted(r['enqueue_to_reap_ms'] for r in part)
            intervals = [r['ticks']-q['ticks'] for q,r in zip(part,part[1:])]
            clock = capture['clock_hz']
            if label == 'full' and (abs(fmean(v)-scores[key]['mean_vmaf']) > 1e-5
                                    or sum(raw_sizes) != scores[key]['native_bytes']):
                raise ValueError(f'Inconsistent statistics for {folder}/{key}')
            yield dict(profile=hex(capture['profile']), clip=scene, window=label, first=start, frames=count, codec=key,
                keyframes=sum(r['key'] for r in part),
                key_bytes=sum(r['packet_bytes'] for r in part if r['key']), native_bytes=total[-1],
                mbps=total[-1]*240e-6/count, peak_1s_mbps=max(rolling),
                peak_1s_first=start+peak_start,
                peak_1s_keys=sum(r['key'] for r in part[peak_start:peak_start+30]),
                peak_packet_bytes=max(raw_sizes), mean_vmaf=fmean(v),
                p05_vmaf=sorted(v)[ceil(.05*count)-1], min_vmaf=min(v),
                frames_above_90=sum(q > 90 for q in v),
                fpga_fps=clock*len(intervals)/sum(intervals),
                extended_periods=sum(g > clock//30 for g in intervals),
                first_byte_p50_ms=sorted(r['first_cycles'] for r in part)[ceil(.5*count)-1]*1000/clock,
                last_byte_p95_ms=sorted(r['last_cycles'] for r in part)[ceil(.95*count)-1]*1000/clock,
                enqueue_to_reap_p50_ms=host[ceil(.5*count)-1], enqueue_to_reap_p95_ms=host[ceil(.95*count)-1])


def export(base, output, clips=INFO):
    rows = [row for clip in clips for row in metrics(base/clip)]
    with output.open('x', newline='') as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k: round(v, 6) if isinstance(v, float) else v for k,v in row.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path, help='directory containing scored flights')
    parser.add_argument('output', type=Path, help='new CSV file')
    parser.add_argument('--clips', nargs='+', choices=INFO, default=list(INFO),
                        help='Include only selected flights')
    args = parser.parse_args()
    export(args.base, args.output, args.clips)
