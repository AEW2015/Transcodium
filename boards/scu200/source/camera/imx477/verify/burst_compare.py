"""Replay the previous AV2 profile on identical camera inputs.

    python3 verify/burst_compare.py --adaptive build/adaptive-chart
    python3 verify/burst_compare.py --detail build/detail-chart
    python3 verify/burst_compare.py build/burst-chart build/burst-dim
    python3 verify/burst_compare.py --model build/my-motion-replay-burst

Keep the scored inputs intact. Per worker, a 500-frame replay uses about
3.1 GB of temporary I420 files. Only encoded bytes, scores and reports remain.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from motion_compare import FPS, inspect_stream, load, summarize, trace
from av2_benchmark import (MODEL, RAW_BYTES, VISIBLE_BYTES, decoder, file_hash,
                           packets, pct, require, timing)
from av_bitrate import distribution
from cam8 import PROFILES_BY_NAME, TICKS
from dual_report import summarize as physical


def candidate(folder, model, detail=False, adaptive=False):
    label = 'adaptive' if adaptive else 'detail' if detail else 'burst'
    expected = PROFILES_BY_NAME[label]
    if model:
        sub = folder/label
        info = load(sub/'quality.json')
        require(info['source'] == 'AV2 AC software model' and info['motion'] and info['burst']
                and info.get('detail', False) == (detail or adaptive)
                and info.get('adaptive', False) == adaptive
                and (info['limit'], info['ac_deadzone'], info['boost'], info['dc_deadzone']) == (25, 3, 32, 2)
                and info['inter_qindex'] == 128 and info['stock_matching_frames'] == info['frames'],
                f'Expected motion_replay.py --{label} output')
        return info, sub, sub/'stream.ivf'
    report = physical(folder)
    capture = load(folder/'capture.json')
    info, rows = report['AV02'], capture['rows']['AV02']
    require(report['profile'] == expected and report['clock_hz'] == TICKS
            and all(capture[k] == report[k] for k in ('source','format','scene','count','clock_hz'))
            and info['source'] == report['source'] and info['scene'] == report['scene'],
            f'Expected scored cam8 {label} capture')
    require(timing(rows) == info['timing'], 'Capture timing mismatch')
    ivf = folder/'AV02.ivf'
    with (folder/'reference.i420').open('rb') as raw:
        for i, (row, unit) in enumerate(zip(rows, packets(ivf, 'AV02', len(rows)), strict=True)):
            require(sha256(raw.read(RAW_BYTES)).hexdigest() == row['raw_sha256']
                    and sha256(unit).hexdigest() == row['packet_sha256']
                    and len(unit) == row['packet_bytes'], f'Unmatched picture {i}')
    require([i for i,r in enumerate(rows) if r['key']] == info['key_indices'], 'Key flag mismatch')
    info.update(supplied_image_sha256=report['supplied_image_sha256'],
                sensor_elapsed_s=(rows[-1]['ticks']-rows[0]['ticks'])/TICKS)
    return info, folder/'AV02', ivf


def describe(info, folder, ivf):
    require(file_hash(ivf) == info['ivf_sha256'], 'Changed AV2 stream')
    for name, field in (('decoded','decoded_visible_sha256'), ('visible','visible_sha256')):
        path = folder/f'{name}.i420'
        require(path.stat().st_size == VISIBLE_BYTES*info['frames'] and file_hash(path) == info[field],
                f'Changed {name} VMAF input')
    sizes, keys = inspect_stream(ivf, 'AV02', info['frames'])
    record, series = summarize(info, folder/'scores.json', sizes, keys)
    rates = series[-1]
    if rates:
        record['rolling_mbps'] = dict(distribution(rates), p50=pct(rates,.5), p99=pct(rates,.99))
    return record, series


def run(folder, output, model=False, detail=False, adaptive=False):
    from av2_quality_replay import point
    old_name, new_name = (('detail', 'adaptive') if adaptive else
                          ('burst', 'detail') if detail else ('motion', 'burst'))
    folder = folder.resolve(strict=True)
    ref = folder/'reference.i420'
    info, logs, ivf = candidate(folder, model, detail, adaptive)
    n = info['frames']
    require(info['model'] == MODEL and info['decoder_sha256'] == file_hash(decoder()),
            'Need the same stock AVM decoder and VMAF model')
    require(ref.stat().st_size == RAW_BYTES*n and file_hash(ref) == info['reference_sha256'],
            'Raw input changed')
    current, samples = describe(info, logs, ivf)
    output.mkdir(parents=True, exist_ok=True)
    out = output/folder.name
    require(not out.exists(), f'Choose a new output folder for {out}')
    start = monotonic()
    with TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp)
        (work/'reference.i420').symlink_to(ref.resolve(strict=True))
        replay = point(work, current['scene'], n, (25,3,32), motion=True,
                       burst=detail or adaptive, detail=adaptive)
        for field in ('reference_sha256','visible_sha256','frames','codec','color','scene',
                      'model','vmaf_version','decoder_sha256'):
            require(current[field] == replay[field], f'Unmatched input or scoring at {field}')
        sub = work/old_name
        previous, old = describe(replay, sub, sub/'stream.ivf')
        if adaptive:
            require(old[1:3] == samples[1:3] and
                    current['decoded_visible_sha256'] == previous['decoded_visible_sha256'],
                    'Adaptive coding changed the key schedule, visible reconstruction or scores')
        out.mkdir()
        for name in ('stream.ivf','scores.json'):
            (sub/name).replace(out/f'{old_name}-{name}')
    trace(out/'frames.csv', {old_name: old, new_name: samples}, n)
    windows = list(zip(old[-1], samples[-1], strict=True))
    delta = dict(rate_change_pct=100*(current['native_bytes']/previous['native_bytes']-1),
                 mean_vmaf_delta=current['mean_vmaf']-previous['mean_vmaf'],
                 min_vmaf_delta=current['min_vmaf']-previous['min_vmaf'],
                 max_30_mbps_delta=current['max_30_mbps']-previous['max_30_mbps'] if windows else None,
                 windows=len(windows), **{f'{new_name}_lower': sum(a>b for a,b in windows),
                 f'{new_name}_same': sum(a==b for a,b in windows),
                 f'{new_name}_higher': sum(a<b for a,b in windows)})
    if detail or adaptive:
        delta['peak_packet_bytes_delta'] = current['peak_bytes'] - previous['peak_bytes']
    result = dict(input=folder.name, mode='model vs model' if model else f'cam8 FPGA vs {old_name} model',
                  fps=FPS, frames=n, replay_and_score_s=monotonic()-start)
    result[f'{old_name}_profile'] = PROFILES_BY_NAME[old_name]
    result[f'{new_name}_profile'] = PROFILES_BY_NAME[new_name]
    result[old_name] = previous
    result[new_name] = current
    result[f'{new_name}_vs_{old_name}'] = delta
    (out/'results.json').write_text(json.dumps(result, indent=2)+'\n')
    print(folder.name, result['mode'], delta, flush=True)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('folders', nargs='+', type=Path, help='Scored dual_capture.py directories')
    parser.add_argument('--model', action='store_true', help='Use motion_replay.py output directories')
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument('--detail', action='store_true', help='Compare detail against burst (default compares burst against motion)')
    profile.add_argument('--adaptive', action='store_true', help='Compare adaptive against detail and verify identical pixels')
    parser.add_argument('--jobs', type=int, default=1, help='Parallel clips, one by default')
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1]/'build/burst-comparisons')
    args = parser.parse_args()
    with ProcessPoolExecutor(max_workers=args.jobs, mp_context=get_context('spawn')) as pool:
        tasks = [pool.submit(run, p, args.output, args.model, args.detail, args.adaptive) for p in args.folders]
        for task in tasks:
            task.result()
