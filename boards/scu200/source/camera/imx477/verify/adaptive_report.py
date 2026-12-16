"""Audit paired adaptive RTL replays against archived detail packets and scores.

Each input directory is named after the take. It contains the scored
adaptive/ model and timed/ RTL output from replay_tiles.py --timed. The
synthetic case uses planar/ and overflow/ and needs a detail/ replay.
Use j31-<scene> for the second set from detail/hardware.json.
"""
import argparse
import csv
import json
from math import isclose
from pathlib import Path
from statistics import fmean

from compare_prototype import ARCHIVE, FPS, MODEL, archived, file_hash, frozen_matches
from compare_prototype import load, metrics, replay, require

SWEEPS = ('first', 'second', 'third', 'cam3')


def recorded(take):
    if not take.startswith('j31-'):
        clip = load(ARCHIVE/'replay.json')['clips'][take]
        return clip, 'detail replay'
    saved = load(ARCHIVE/'hardware.json')['captures'][take[4:]]
    require(saved['profile'] == 0x80380650, 'Unexpected board profile')
    r = saved['AV02']
    clip = {k: r[k] for k in ('reference_sha256', 'decoder_sha256', 'visible_sha256')}
    clip.update(libvmaf=r['vmaf_version'], detail=r)
    return clip, 'detail FPGA'


def collect(folder):
    name = folder.name
    clip, source = recorded(name)
    baseline = clip['detail']
    info, new = replay(folder/'adaptive', clip)
    require(info['adaptive'] and info['detail'], 'Expected adaptive detail')
    timed = name != 'synthetic'
    if timed:
        old = archived(name, clip)
    else:
        original, old = replay(folder/'detail', clip)
        require(original['ivf_sha256'] == baseline['ivf_sha256'], 'Different detail bitstream')
    for field, value in metrics(old).items():
        if field in baseline:
            require(isclose(baseline[field], value) if isinstance(value, float)
                    else baseline[field] == value, f'Archived {name} differs at {field}')
    require(info['decoded_visible_sha256'] == baseline['decoded_visible_sha256']
            and old[1:3] == new[1:3] and frozen_matches(old, info['frozen_tile_bytes']),
            f'{name} changed pixels, keys, scores or fixed costs')
    sim = folder/('timed' if timed else 'planar')
    rtl = load(sim/'verified.json')
    require(rtl['timed'] == timed and rtl['ivf_sha256'] == file_hash(sim/'stream.ivf'),
            'Unexpected RTL stream or test mode')
    for field in ('frames', 'reference_sha256', 'key_indices', 'decoder_sha256',
                  'ivf_sha256', 'decoded_visible_sha256'):
        require(info[field] == rtl[field], f'{name} RTL and model disagree at {field}')
    proof = {}
    if timed:
        peak = rtl['peak_cycles']
        require(rtl['aborts'] == peak['pixel_stalls'] == 0
                and peak['last_cycle'] < rtl['min_period_cycles'], 'Camera timing failed')
        with (sim/'metrics.csv').open() as f:
            rows = list(csv.DictReader(f))
        require(len(rows) == rtl['frames'] and all(r['status'] == 'ok' for r in rows),
                'Incomplete camera run')
        proof['key_first_cycles'] = [int(r['first_cycle']) for r in rows if int(r['key'])]
    else:
        with (folder/'overflow/metrics.csv').open() as f:
            overflow, = csv.DictReader(f)
        require(overflow['status'] == 'overflow', 'Review synthetic ingress result')
        proof['timed_failure'] = overflow
    proof.update(baseline=source, detail_ivf_sha256=baseline['ivf_sha256'],
                 detail_decoded_sha256=baseline['decoded_visible_sha256'],
                 visible_sha256=clip['visible_sha256'], libvmaf=clip['libvmaf'],
                 rtl=rtl, detail=metrics(old), adaptive=metrics(new),
                 windows_smaller=sum(y < x for x, y in zip(old[3], new[3], strict=True)))
    frames = [(name, i, int(i in new[1]), a, b, score)
              for i, (a, b, score) in enumerate(zip(old[0], new[0], new[2], strict=True))]
    return proof, frames


def summarize(clips, rows, group):
    records = [clips[name] for name in group]
    scores = [r[-1] for r in rows if r[0] in group]
    total = dict(takes=group, frames=len(scores), mean_vmaf=fmean(scores), min_vmaf=min(scores),
                 above_90=sum(x > 90 for x in scores),
                 windows_smaller=sum(c['windows_smaller'] for c in records))
    for profile in ('detail', 'adaptive'):
        takes = [c[profile] for c in records]
        count = sum(t['native_bytes'] for t in takes)
        total[profile] = dict(native_bytes=count, mean_mbps=count*8*FPS/1e6/len(scores),
                              peak_30_mbps=max(t['max_30_mbps'] for t in takes),
                              peak_bytes=max(t['peak_bytes'] for t in takes),
                              **{k: sum(t[k] for t in takes)
                                 for k in ('windows', 'windows_above_5_5', 'key_count')})
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('takes', type=Path, nargs='+')
    args = parser.parse_args()
    clips, rows = {}, []
    for folder in args.takes:
        require(folder.name not in clips, 'Duplicate take')
        clips[folder.name], trace = collect(folder)
        rows.extend(trace)
    groups = dict(motion=SWEEPS, other=('chart', 'dim', 'bars', 'switch'),
                  paired=('j31-chart', 'j31-dim', 'j31-bars', 'j31-switch'))
    totals = {k: summarize(clips, rows, g) for k, g in groups.items() if set(g) <= clips.keys()}
    report = dict(profile='0x80380750', reference='0x80380650', fps=FPS, model=MODEL,
                  clock_hz=187500000, adaptive_source='RTL simulation with stock AVM decode',
                  aggregate=totals, clips=clips)
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output/'frames.csv').open('x', newline='') as f:
        writer = csv.writer(f, lineterminator='\n')
        writer.writerow(('take', 'index', 'key', 'detail_bytes', 'adaptive_bytes', 'vmaf'))
        writer.writerows(rows)
    with (args.output/'replay.json').open('x') as f:
        f.write(json.dumps(report, indent=2, allow_nan=False)+'\n')
    print('ADAPTIVE_REPORT_PASS', len(clips), len(rows))


if __name__ == '__main__':
    main()
