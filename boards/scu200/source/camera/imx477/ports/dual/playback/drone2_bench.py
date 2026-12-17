#!/usr/bin/env python3
"""Compare two staged drone RTL builds over equal 1080p30 window prefixes.

Each window starts with fresh encoder and decoder state. Rates count native
packets including headers. A peak over a second needs at least 30 pictures.
Latency starts at issue of the simulated AXI playback job. It excludes PCIe,
software, source conversion and decoding. Use a new output directory per run.
"""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import csv
from hashlib import sha256
import json
from math import isclose
import os
import shutil
from pathlib import Path
from statistics import fmean
import subprocess
import sys
from tempfile import TemporaryDirectory

from prepare import prepare
from report import HZ, MANIFEST, PERIOD, digest, load, ms, p95, require, save_table

HERE = Path(__file__).resolve().parent
DEFAULT_ROOT = HERE.parents[2] / 'build/ddr-playback'
WINDOWS = MANIFEST['tests']
CODECS = ('AV01', 'AV02')
RAW_BYTES = 1920 * 1088 * 3 // 2


def inputs(args, name, tmp):
    test = WINDOWS[name]
    src = MANIFEST[test['clip']]
    folder = args.inputs/name if args.inputs else None
    if folder and folder.exists():
        for filename, field in [('reference.i420', 'raw_sha256'), ('playback.yuyv', 'ddr_sha256')]:
            require(digest(folder/filename) == test[field], f'Changed input {folder/filename}')
    else:
        folder = tmp/'input'
        prepare(args.source/src['filename'], folder, test['start'], args.frames, src['sha256'])
    raw = folder/'reference.i420'
    ram = folder/'playback.yuyv'
    with raw.open('rb') as source:
        whole = sha256()
        hashes = []
        for _ in range(args.frames):
            data = source.read(RAW_BYTES)
            require(len(data) == RAW_BYTES, f'Short input for {name}')
            hashes.append(sha256(data).hexdigest())
            whole.update(data)
    if args.frames == test['frames']:
        require(whole.hexdigest() == test['raw_sha256'] and digest(ram) == test['ddr_sha256'],
                f'Full window digest mismatch for {name}')
    return raw, ram, whole.hexdigest(), hashes


def replay(build, root, name, n, raw, ram, tmp):
    # Separate processes isolate the per-build header overrides in verify.py.
    dest = root/name
    log = root/f'{name}.log'
    env = dict(os.environ, CAM8_RAM=str(ram), CAM8_SCRATCH=str(tmp))
    cmd = [sys.executable, '-B', HERE/'verify.py', build/'sim', raw, dest,
           '--frames', str(n), '--scene', name]
    try:
        with log.open('x') as stdout:
            subprocess.run(cmd, stdout=stdout, stderr=subprocess.STDOUT, env=env, check=True)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f'Replay failed in {dest}. See {log}\n{log.read_text()[-1000:]}') from exc
    finally:
        # verify.py emits either a symlink or a private copy of the prefix.
        (dest/'reference.i420').unlink(missing_ok=True)


def reuse(source, dest):
    # Keep reports self-contained without carrying over temporary reference files.
    for filename in ('capture.json', 'results.json', 'timings.csv', 'AV01.ivf', 'AV02.ivf',
                     'AV01/scores.json', 'AV02/scores.json'):
        path = dest/filename
        path.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source/filename, path)


def inspect(folder, name, build, raw_hash, hashes, profile, control):
    capture = load(folder/'capture.json')
    result = load(folder/'results.json')
    n = len(hashes)
    for record in (capture, result):
        require(record['count'] == n and record['scene'] == name and record['clock_hz'] == HZ
                and record['source'] == 'cam8 Verilator playback simulation'
                and record['simulator_sha256'] == build['sim_sha256']
                and record['variant'] == build['config'], f'Wrong build or scene in {folder}')
    with (folder/'timings.csv').open() as f:
        timings = [{key: int(value) for key, value in row.items()} for row in csv.DictReader(f)]
    require(len(timings) == n and all(t['frame'] == i and t['period'] == PERIOD
            and t['first_planar'] + t['pair_done'] < PERIOD for i, t in enumerate(timings)),
            f'Invalid frame cadence in {folder}')
    rows = []
    for codec in CODECS:
        stats = result[codec]
        frames = capture['rows'][codec]
        scores = load(folder/codec/'scores.json')
        require(stats['frames'] == n and stats['reference_sha256'] == raw_hash
                and [r['raw_sha256'] for r in frames] == hashes
                and [r['ticks'] for r in frames] == [i*PERIOD for i in range(n)]
                and stats['ivf_sha256'] == digest(folder/f'{codec}.ivf')
                and stats['model'] == 'vmaf_v0.6.1' and stats['vmaf_version'] == scores['version']
                and [f['frameNum'] for f in scores['frames']] == list(range(n)),
                f'Invalid reference, IVF or VMAF in {folder}/{codec}')
        if control:
            require(all(stats[k] == control[codec][k] for k in
                        ('visible_sha256', 'decoder_sha256', 'vmaf_version', 'model')),
                    f'Incompatible scoring pipeline for {name}/{codec}')
        values = [f['metrics']['vmaf'] for f in scores['frames']]
        require(isclose(fmean(values), stats['mean_vmaf'])
                and sum(r['packet_bytes'] for r in frames) == stats['native_bytes']
                and [i for i, r in enumerate(frames) if r['key']] == stats['key_indices'],
                f'Incorrect score, bytes or key schedule for {folder}/{codec}')
        for i, (r, t, value) in enumerate(zip(frames, timings, values, strict=True)):
            rows.append(dict(window=name, clip=WINDOWS[name]['clip'], profile=profile, codec=codec,
                frame=i, source_frame=WINDOWS[name]['start']+i, key=int(r['key']),
                native_bytes=r['packet_bytes'], vmaf=value,
                first_ms=ms(t['first_planar']+r['first_cycles']),
                last_ms=ms(t['first_planar']+r['last_cycles']),
                pair_ms=ms(t['first_planar']+t['pair_done'])))
    return rows, result


def summarize(rows):
    sizes = [r['native_bytes'] for r in rows]
    scores = [r['vmaf'] for r in rows]
    # Only form one-second windows within the same continuous replay.
    peaks = [sum(sizes[i:i+30])*8e-6 for i in range(len(rows)-29)
             if rows[i]['window'] == rows[i+29]['window']]
    return dict(frames=len(rows), keys=sum(r['key'] for r in rows), native_bytes=sum(sizes),
                mbps=fmean(sizes)*240e-6, peak_packet_bytes=max(sizes),
                peak_1s_mbps=max(peaks, default=None), mean_vmaf=fmean(scores),
                min_vmaf=min(scores), above_90=sum(v > 90 for v in scores),
                first_p95_ms=p95([r['first_ms'] for r in rows]),
                last_p95_ms=p95([r['last_ms'] for r in rows]), last_max_ms=max(r['last_ms'] for r in rows),
                pair_max_ms=max(r['pair_ms'] for r in rows))


def compare(rows, window):
    summaries = []
    for codec in CODECS:
        for profile in ('baseline', 'candidate'):
            stats = summarize([r for r in rows if r['profile'] == profile and r['codec'] == codec])
            if profile == 'baseline':
                baseline = stats
            stats['delta_pct'] = 100*(stats['mbps']/baseline['mbps']-1)
            stats['delta_vmaf'] = stats['mean_vmaf']-baseline['mean_vmaf']
            summaries.append(dict(window=window, codec=codec, profile=profile, **{
                k: round(v, 6) if isinstance(v, float) else v for k, v in stats.items()}))
            if profile == 'candidate':
                print(f"{window:20s} {codec}  {stats['mbps']:7.3f} Mb/s ({stats['delta_pct']:+6.2f}%)  "
                      f"VMAF {stats['mean_vmaf']:7.3f} ({stats['delta_vmaf']:+6.3f})  "
                      f"keys {stats['keys']}/{stats['frames']}", flush=True)
    return summaries


def run(args):
    builds = {}
    for profile in ('baseline', 'candidate'):
        folder = getattr(args, profile)
        subprocess.run(['sha256sum', '--quiet', '-c', 'drone.sha256'], cwd=folder, check=True)
        builds[profile] = dict(sim_sha256=digest(folder/'sim'), config=load(folder/'drone.json'))
    args.out.mkdir(parents=True)
    for profile in builds:
        (args.out/profile).mkdir()
    metadata = dict(builds=builds, frames=args.frames, windows=args.windows,
                    clips_sha256=digest(HERE/'clips.json'), full_clocks='CAM8_FULL_CLOCKS' in os.environ,
                    reuse_baseline=str(args.reuse_baseline) if args.reuse_baseline else None)
    (args.out/'run.json').write_text(json.dumps(metadata, indent=2)+'\n')

    def worker(name):
        rows = []
        control = None
        with TemporaryDirectory(dir=args.out) as path:
            tmp = Path(path)
            raw, ram, raw_hash, hashes = inputs(args, name, tmp)
            for profile, build in builds.items():
                root = args.out/profile
                if profile == 'baseline' and args.reuse_baseline:
                    reuse(args.reuse_baseline/name, root/name)
                else:
                    replay(getattr(args, profile), root, name, args.frames, raw, ram, tmp)
                frames, control = inspect(root/name, name, build, raw_hash, hashes, profile, control)
                rows.extend(frames)
        return rows, compare(rows, name)

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        groups = list(pool.map(worker, args.windows))
    frames = [r for rows, _ in groups for r in rows]
    report = [r for _, summaries in groups for r in summaries] + compare(frames, 'all')
    save_table(args.out/'frames.csv', frames)
    save_table(args.out/'report.csv', report)
    print(f'RTL_COMPARISON_PASS {len(args.windows)} windows × {args.frames} frames per build')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path, help='Staged baseline directory containing sim and drone.json')
    parser.add_argument('candidate', type=Path, help='Staged candidate directory')
    parser.add_argument('out', type=Path, help='New output directory')
    parser.add_argument('--frames', type=int, default=6, help='Prefix length per window, default 6')
    parser.add_argument('--jobs', type=int, default=3, help='Concurrent windows, default 3')
    parser.add_argument('--windows', nargs='+', choices=WINDOWS, default=list(WINDOWS))
    parser.add_argument('--source', type=Path, default=DEFAULT_ROOT/'source', help='Original files from fetch.py')
    parser.add_argument('--inputs', type=Path, help='Optional directory of prepared, digest-checked windows')
    parser.add_argument('--reuse-baseline', type=Path,
                        help='Reuse prior baseline windows, validating build and input hashes')
    args = parser.parse_args()
    if args.jobs < 1 or not 1 <= args.frames <= min(WINDOWS[k]['frames'] for k in args.windows):
        parser.error('Use positive jobs and a prefix that fits every requested window')
    if len(set(args.windows)) != len(args.windows):
        parser.error('Select each window only once')
    run(args)
