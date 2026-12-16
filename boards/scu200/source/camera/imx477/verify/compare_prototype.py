r"""Compare a scored AV2 software prototype to one pinned detail replay.

    python3 verify/compare_prototype.py --take first --candidate build/run/prototype \
        --output build/compare-first

The input directory holds quality.json, scores.json and stream.ivf. This reads
the recorded stock decoder and reference hashes without decoding or rescoring.
Per-frame CSV rates end at the row index. Peak ranges use inclusive indices.
"""
import argparse
import csv
import json
from math import isclose
from pathlib import Path
import re
from statistics import fmean

from motion_compare import FPS, inspect_stream, load, summarize, trace
from av2_benchmark import COLOR, MODEL, VISIBLE_BYTES, file_hash, pct, require
from av2_packet import packet

ARCHIVE = Path(__file__).resolve().parents[1]/'ports/dual/detail'


def replay(folder, clip):
    """Check the saved model and stock AVM pass. Allow new encoder options."""
    info = load(folder/'quality.json')
    n = clip['detail']['frames']
    for field in ('reference_sha256', 'visible_sha256', 'decoder_sha256'):
        require(info[field] == clip[field], f'Unmatched {field}')
    require(info['codec'] == 'AV02' and info['color'] == COLOR and info['model'] == MODEL
            and info['vmaf_version'] == clip['libvmaf'], 'Unmatched codec, crop or VMAF version')
    require(info['stock_matching_frames'] == info['frames'] == n,
            'Need a complete stock-matched AV2 replay')
    require(re.fullmatch('[0-9a-f]{64}', info['decoded_visible_sha256']),
            'Missing stock reconstruction digest')
    for name, field in (('visible', 'visible_sha256'), ('decoded', 'decoded_visible_sha256')):
        path = folder/f'{name}.i420'
        if path.exists():
            require(path.stat().st_size == n*VISIBLE_BYTES and file_hash(path) == info[field],
                    f'Changed {name} VMAF input')
    ivf = folder/'stream.ivf'
    require(file_hash(ivf) == info['ivf_sha256'], 'Changed AV2 stream')
    sizes, keys = inspect_stream(ivf, 'AV02', n)
    record, series = summarize(info, folder/'scores.json', sizes, keys)
    require(record['worst_index'] == info['worst_index'], 'VMAF minimum index mismatch')
    return info, series


def archived(take, clip):
    # The fourth hand sweep was named "holdout" when frames.csv was exported.
    label = 'holdout' if take == 'cam3' else take
    source = 'hardware.csv' if take.startswith('j31-') else 'frames.csv'
    with (ARCHIVE/source).open(newline='') as src:
        rows = [r for r in csv.DictReader(src) if r['take'] == label]
    require(rows, f'No archived rows for {take}. Supply --detail-replay with its scored detail directory')
    require([int(r['index']) for r in rows] == list(range(clip['detail']['frames'])),
            'Missing or reordered detail frames')
    sizes = [int(r['detail_bytes']) for r in rows]
    values = [float(r['detail_vmaf']) for r in rows]
    require(min(sizes) > 0 and all(0 <= v <= 100 for v in values), 'Invalid detail data')
    rates = [sum(sizes[i:i+FPS])*8/1e6 for i in range(len(rows)-FPS+1)]
    return sizes, set(clip['detail']['key_indices']), values, rates


def metrics(series):
    sizes, keys, values, rates = series
    n = len(sizes)
    require(rates and keys and min(keys) == 0 and max(keys) < n,
            'Need a key followed by at least 29 pictures')
    start = rates.index(max(rates))
    return dict(frames=n, native_bytes=sum(sizes), key_indices=sorted(keys), key_count=len(keys),
                peak_bytes=max(sizes), peak_packet_index=sizes.index(max(sizes)), p95_bytes=pct(sizes,.95),
                mbps_at_30fps=sum(sizes)*FPS*8/1e6/n, windows=len(rates),
                max_30_mbps=max(rates), p95_30_mbps=pct(rates,.95),
                peak_window_start=start, peak_window_end=start+FPS-1,
                windows_above_5_5=sum(r > 5.5 for r in rates),
                mean_vmaf=fmean(values), p05_vmaf=pct(values,.05), min_vmaf=min(values),
                worst_index=values.index(min(values)),
                frames_above_90=sum(v > 90 for v in values), frames_below_90=sum(v < 90 for v in values))


def frozen_matches(old, frozen):
    """Include the variable-length OBU sizes when checking the controller's cost."""
    sizes, keys, _, _ = old
    require(len(frozen) == len(sizes) and all(isinstance(x, int) and 0 < x <= 4*1024**2 for x in frozen),
            'Invalid frozen tile lengths')
    index = 0
    for i, length in enumerate(frozen):
        index = 0 if i in keys else index+1
        if len(packet(bytes(length), index, ac=True, motion=True)) != sizes[i]:
            return False
    return True


def compare(take, candidate, output, detail_replay=None):
    archive = load(ARCHIVE/'replay.json')
    require(archive['profile'] == '0x80380650' and archive['fps'] == FPS
            and archive['model'] == MODEL, 'Unexpected detail archive')
    take = 'cam3' if take == 'holdout' else take
    require(take in archive['clips'], f'Unknown detail take {take}')
    clip = archive['clips'][take]
    baseline = clip['detail']
    if detail_replay:
        original, old = replay(detail_replay, clip)
        for field in ('ivf_sha256', 'decoded_visible_sha256'):
            require(original[field] == baseline[field], f'Detail replay differs at {field}')
    else:
        old = archived(take, clip)
    detail = metrics(old)
    for field, expected in baseline.items():
        if field not in ('ivf_sha256', 'decoded_visible_sha256'):
            actual = detail[field]
            require(isclose(actual, expected) if isinstance(expected, float) else actual == expected,
                    f'Detail archive differs at {field}')
    info, new = replay(candidate, clip)
    prototype = metrics(new)
    if info['ivf_sha256'] == baseline['ivf_sha256']:
        require(info['decoded_visible_sha256'] == baseline['decoded_visible_sha256'] and old == new,
                'Identical streams have different decoded results')
    delta = {k+'_delta': prototype[k]-detail[k] for k in (
        'native_bytes', 'p95_bytes', 'peak_bytes', 'mbps_at_30fps', 'p95_30_mbps', 'max_30_mbps',
        'windows_above_5_5', 'mean_vmaf', 'p05_vmaf', 'min_vmaf', 'frames_below_90', 'key_count')}
    delta['rate_change_pct'] = 100*(prototype['native_bytes']/detail['native_bytes']-1)
    delta.update(same_decoded_visible=info['decoded_visible_sha256'] == baseline['decoded_visible_sha256'],
                 same_key_indices=old[1] == new[1], same_frame_scores=old[2] == new[2])
    if 'frozen_tile_bytes' in info:
        delta['frozen_matches_detail'] = frozen_matches(old, info['frozen_tile_bytes'])
    result = dict(take=take, mode='AV2 software replay', fps=FPS, frames=detail['frames'],
                  reference_sha256=clip['reference_sha256'], visible_sha256=clip['visible_sha256'],
                  decoder_sha256=clip['decoder_sha256'], libvmaf=clip['libvmaf'], model=MODEL,
                  detail_profile=archive['profile'], detail={**baseline, **detail},
                  prototype={**info, **prototype}, prototype_vs_detail=delta)
    output.mkdir(parents=True, exist_ok=True)
    require(not any(output.iterdir()), 'Choose a new or empty output directory')
    trace(output/'frames.csv', {'detail': old, 'prototype': new}, detail['frames'])
    (output/'results.json').write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--take', required=True, help='Detail take such as first, second, third or cam3')
    parser.add_argument('--candidate', type=Path, required=True, help='Scored prototype directory')
    parser.add_argument('--output', type=Path, required=True, help='New or empty report directory')
    parser.add_argument('--detail-replay', type=Path, help='Scored detail directory for clips without CSV rows')
    args = parser.parse_args()
    result = compare(args.take, args.candidate, args.output, args.detail_replay)
    for name in ('detail', 'prototype'):
        r = result[name]
        print(name, 'mean_Mbps', round(r['mbps_at_30fps'], 6), 'peak_30_Mbps', r['max_30_mbps'],
              'mean_VMAF', round(r['mean_vmaf'], 4), 'min_VMAF', r['min_vmaf'])
    print(result['take'], result['prototype_vs_detail'])


if __name__ == '__main__':
    main()
