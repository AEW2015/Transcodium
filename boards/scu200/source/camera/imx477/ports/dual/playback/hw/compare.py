#!/usr/bin/env python3
"""Compare scored SCU200 yuy8 recordings, baseline first and candidate second.

Pass two directories containing one subdirectory per flight and a new CSV path.
The default compares Drone 1 with Drone 2. To compare Drone 2 with Drone 3,
use --baseline-profile 0x80380980 --candidate-profile 0x80380a80.
All rates include native packet headers at 30 Hz. Each peak spans 30 consecutive
pictures in one flight. Percent changes are relative to the baseline. The
above-90 change uses percentage points. First and last byte latencies start at
the first accepted planar word. Host submission to paired result overlaps these
events and includes queueing and diagnostic DMA in both directions.

This checks archived score reports, native packets and matching input hashes.
Run score.py first to independently decode each recording and compute VMAF.
"""
import argparse
import csv
from itertools import accumulate
import json
from math import isclose
from pathlib import Path
import re
from statistics import fmean

from drone_profiles import BASELINE, LABELS, TUNED
from review import CODECS, INFO, MANIFEST
from score import TICKS, _inspect, _quality, latency, pct

SOURCE = 'SCU200 yuy8 LPDDR5 replay'
PERIOD = TICKS // 30


def load(path):
    return json.loads(path.read_text())


def check(ok, message):
    if not ok:
        raise ValueError(message)


def recording(folder, clip, profile):
    """Check both streams and identify their common time and input sequence."""
    capture = load(folder/'capture.json')
    results = load(folder/'results.json')
    n = INFO[clip]['frames']
    for data in (capture, results):
        check(data['format'] == 'CPR8' and data['source'] == SOURCE and data['scene'] == clip
              and data['full_clip'] is True and data['profile'] == profile
              and data['count'] == data['verified_frames'] == n and data['clock_hz'] == TICKS,
              f'Expected full hardware profile {profile:#x} in {folder}')
    check(all(results[k] == v for k, v in capture.items() if k not in (*CODECS, 'rows')),
          f'Capture metadata differs from scoring metadata in {folder}')
    image = capture['supplied_image_sha256']
    check(image is None or re.fullmatch('[0-9a-f]{64}', image), f'Invalid image hash in {folder}')
    stream = capture['rows']
    shared = ('profile', 'sensor_id', 'raw_sha256', 'ticks', 'dma_result_bytes', 'enqueue_to_reap_ms')
    for i, (a, b) in enumerate(zip(stream['AV01'], stream['AV02'], strict=True)):
        check(a['profile'] == profile and a['sensor_id'] == i+1
              and all(a[k] == b[k] for k in shared)
              and re.fullmatch('[0-9a-f]{64}', a['raw_sha256'])
              and isinstance(a['ticks'], int) and a['ticks'] >= 0
              and 0 < a['dma_result_bytes'] <= 4*1024*1024
              and 0 < a['enqueue_to_reap_ms'] < float('inf'),
              f'Unpaired or incorrect footer at {folder} frame {i}')
    rows = stream['AV01']
    transport = capture['transport']
    check(len(rows) == transport['frames'] == n and n >= 30
          and transport['input_bytes'] == n*4_147_200
          and transport['output_bytes'] == sum(r['dma_result_bytes'] for r in rows)
          and transport['elapsed_s'] > 0 and isclose(transport['fps'], n/transport['elapsed_s']),
          f'Incomplete transport in {folder}')
    gaps = [b['ticks']-a['ticks'] for a, b in zip(rows, rows[1:])]
    check(min(gaps) >= PERIOD and sum(g > PERIOD for g in gaps) == capture['extended_periods']
          and isclose(TICKS*len(gaps)/sum(gaps), capture['start_fps'])
          and isclose(max(gaps)*1000/TICKS, capture['max_period_ms'])
          and latency(r['enqueue_to_reap_ms'] for r in rows) == capture['enqueue_to_reap_ms'],
          f'Invalid timing in {folder}')

    for codec in CODECS:
        meta = results[codec]
        series = stream[codec]
        scores = folder/codec/'scores.json'
        # Reuse the scorer's IVF parser, including byte hashes, key flags,
        # packet sizes, timestamps, VMAF order, range and expected frame count.
        check(all(isinstance(r['first_cycles'], int) and isinstance(r['last_cycles'], int)
                  and isinstance(r['key'], bool) for r in series),
              f'Invalid hardware counters in {folder}/{codec}')
        packet = _inspect(folder/f'{codec}.ivf', codec, series, n)
        quality = _quality(scores, n)
        check(meta['scene'] == clip and meta['source'] == SOURCE and meta['vmaf_version']
              and meta['reference_sha256'] == INFO[clip]['padded']
              and meta['visible_sha256'] == INFO[clip]['i420']
              and all(re.fullmatch('[0-9a-f]{64}', meta[k])
                      for k in ('decoder_sha256', 'decoded_visible_sha256'))
              and all(meta[k] == v for fields in (packet, quality, capture[codec])
                      for k, v in fields.items()), f'Incorrect score or packet metadata in {folder}/{codec}')
        for row, frame in zip(series, load(scores)['frames'], strict=True):
            row['vmaf'] = frame['metrics']['vmaf']
            row['clip'] = clip
    return stream, results


def metrics(rows):
    """Pool pictures and latency observations, never crossing a flight boundary."""
    sizes = [r['packet_bytes'] for r in rows]
    vmaf = [r['vmaf'] for r in rows]
    prefix = list(accumulate(sizes, initial=0))
    peaks = ((prefix[i+30]-prefix[i], i) for i in range(len(rows)-29)
             if rows[i]['clip'] == rows[i+29]['clip'])
    peak, start = max(peaks, key=lambda item: item[0])
    gaps = [b['ticks']-a['ticks'] for a, b in zip(rows, rows[1:]) if a['clip'] == b['clip']]
    above = sum(v > 90 for v in vmaf)
    result = dict(frames=len(rows), native_bytes=prefix[-1], mbps=prefix[-1]*240e-6/len(rows),
                  peak_1s_mbps=peak*8e-6, peak_1s_clip=rows[start]['clip'],
                  peak_1s_first=rows[start]['sensor_id']-1,
                  peak_1s_keys=sum(r['key'] for r in rows[start:start+30]),
                  peak_packet_bytes=max(sizes), keyframes=sum(r['key'] for r in rows),
                  key_bytes=sum(r['packet_bytes'] for r in rows if r['key']),
                  mean_vmaf=fmean(vmaf), min_vmaf=min(vmaf), p05_vmaf=pct(vmaf, .05),
                  frames_above_90=above, pct_above_90=100*above/len(rows),
                  fpga_fps=TICKS*len(gaps)/sum(gaps), extended_periods=sum(g > PERIOD for g in gaps))
    for tag, values in (
            ('first_byte', [r['first_cycles']*1000/TICKS for r in rows]),
            ('last_byte', [r['last_cycles']*1000/TICKS for r in rows]),
            ('enqueue_to_reap', [r['enqueue_to_reap_ms'] for r in rows])):
        result.update({f'{tag}_{k}_ms': v for k, v in dict(min=min(values), **latency(values)).items()})
    return result


def comparison(clip, window, codec, runs, images, profiles):
    baseline = metrics(runs['baseline'])
    for profile, tag in profiles.items():
        current = baseline if profile == 'baseline' else metrics(runs[profile])
        row = dict(clip=clip, window=window, codec=codec, profile=profile, profile_id=hex(tag),
                   image_sha256=images[profile], **current,
                   delta_pct=100*(current['mbps']/baseline['mbps']-1),
                   delta_peak_pct=100*(current['peak_1s_mbps']/baseline['peak_1s_mbps']-1),
                   delta_vmaf=current['mean_vmaf']-baseline['mean_vmaf'],
                   delta_above_90_pp=current['pct_above_90']-baseline['pct_above_90'],
                   delta_last_p95_ms=current['last_byte_p95_ms']-baseline['last_byte_p95_ms'])
        yield {k: round(v, 6) if isinstance(v, float) else v for k, v in row.items()}


def compare(baseline, candidate, clips, *, baseline_profile=BASELINE, candidate_profile=TUNED):
    profiles = {'baseline': baseline_profile, 'candidate': candidate_profile}
    check(baseline_profile != candidate_profile and all(tag in LABELS for tag in profiles.values()),
          'Choose two distinct supported hardware profiles')
    check(clips and len(set(clips)) == len(clips), 'Choose distinct clips')
    images, decoders = {}, {}
    pooled = {codec: {p: [] for p in profiles} for codec in CODECS}
    output = []
    for clip in clips:
        runs = {}
        for p, root in [('baseline', baseline), ('candidate', candidate)]:
            runs[p], result = recording(root/clip, clip, profiles[p])
            image = result['supplied_image_sha256']
            check(images.setdefault(p, image) == image, f'Mixed FPGA images in {root}')
            for codec in CODECS:
                meta = result[codec]
                signature = tuple(meta[k] for k in ('decoder_sha256', 'vmaf_version', 'model', 'color'))
                check(decoders.setdefault(codec, signature) == signature,
                      f'Changed decode or scoring settings for {clip}/{codec}')
        check(images['baseline'] is None or images['baseline'] != images['candidate'],
              'Two different FPGA profiles report the same supplied image')
        for i, (a, b) in enumerate(zip(runs['baseline']['AV01'], runs['candidate']['AV01'], strict=True)):
            check(a['raw_sha256'] == b['raw_sha256'], f'Input mismatch at {clip} frame {i}')
        spans = [('full', 0, INFO[clip]['frames'])] + [
            (label, w['start'], w['frames']) for label, w in MANIFEST['tests'].items() if w['clip'] == clip]
        for codec in CODECS:
            for p in profiles:
                pooled[codec][p].extend(runs[p][codec])
            for label, start, n in spans:
                check(0 <= start and 30 <= n and start+n <= INFO[clip]['frames'], f'Bad window {label}')
                pair = {p: runs[p][codec][start:start+n] for p in profiles}
                output.extend(comparison(clip, label, codec, pair, images, profiles))
    for codec in CODECS:
        output.extend(comparison('all', 'full', codec, pooled[codec], images, profiles))
    return output


def export(baseline, candidate, output, clips=INFO, *, baseline_profile=BASELINE, candidate_profile=TUNED):
    rows = compare(baseline, candidate, clips, baseline_profile=baseline_profile,
                   candidate_profile=candidate_profile)
    with output.open('x', newline='') as dest:
        writer = csv.DictWriter(dest, fieldnames=rows[0].keys(), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    for r in rows:
        if r['window'] == 'full' and r['profile'] == 'candidate':
            print(f"{r['clip']:10s} {r['codec']}  {r['mbps']:6.2f} Mb/s ({r['delta_pct']:+6.2f}%)  "
                  f"peak {r['peak_1s_mbps']:6.2f} ({r['delta_peak_pct']:+6.2f}%)  "
                  f"VMAF {r['mean_vmaf']:6.2f} ({r['delta_vmaf']:+5.2f})  "
                  f"{r['pct_above_90']:5.1f}% above 90  "
                  f"last byte P95 {r['last_byte_p95_ms']:5.2f} ms  late {r['extended_periods']}")
    print(f"HARDWARE_COMPARISON_PASS {rows[-1]['frames']} matched frames per build")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path, help='Original scored yuy8 flights')
    parser.add_argument('candidate', type=Path, help='New scored yuy8 flights')
    parser.add_argument('output', type=Path, help='New comparison CSV')
    parser.add_argument('--clips', nargs='+', choices=INFO, default=list(INFO))
    for name, default in (('baseline', BASELINE), ('candidate', TUNED)):
        parser.add_argument(f'--{name}-profile', type=lambda s: int(s, 0), choices=LABELS,
                            default=default, metavar='ID',
                            help=f'Expected {name} CPR8 ID (default {hex(default)})')
    args = parser.parse_args()
    export(args.baseline, args.candidate, args.output, args.clips,
           baseline_profile=args.baseline_profile, candidate_profile=args.candidate_profile)
