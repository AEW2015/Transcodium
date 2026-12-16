"""Score candidate/stream.ivf at nominal 30 Hz, optionally against archived cam6 and AC replays."""
import argparse
import csv
from itertools import accumulate
import json
from math import ceil, isclose
from pathlib import Path
from statistics import fmean
import sys
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'host'))
from av2_benchmark import RAW_BYTES, compare, file_hash, measure, packets, pct, require

FPS = 30
AC = 'l25-d3-b32'


def load(path):
    return json.loads(path.read_text())


def is_key(data, codec):
    if codec == 'AV01':
        require(data[:3] in (b'\x12\x00\x0a', b'\x12\x00\x32'), 'Unknown cam6 header')
        return data[2] == 10
    # AV2 Annex B length precedes each OBU. Sequence header length can change.
    pos, kinds = 0, []
    while pos < len(data):
        size = 0
        for shift in range(0, 56, 7):
            require(pos < len(data), 'Truncated OBU size')
            digit = data[pos]
            pos += 1
            size |= (digit & 127) << shift
            if digit < 128:
                break
        else:
            raise ValueError('Invalid OBU size')
        require(size > 0 and pos+size <= len(data), 'Truncated AV2 OBU')
        kinds.append(data[pos] >> 2)
        pos += size
    require(kinds in ([2,1,4], [2,7]), f'Expected one AV2 tile per picture, got {kinds}')
    return kinds[-1] == 4


def inspect_stream(ivf, codec, count):
    sizes, keys = [], []
    for i, payload in enumerate(packets(ivf, codec, count)):
        if is_key(payload, codec):
            keys.append(i)
        sizes.append(len(payload))
    require(keys and keys[0] == 0, 'First picture must be a key')
    return sizes, keys


def summarize(info, scores, sizes, keys):
    """Use integer bit counts for strict limits. Short inputs have no window pass."""
    report = load(scores)
    require(report['version'] == info['vmaf_version'], 'VMAF version mismatch')
    values = []
    for i, frame in enumerate(report['frames']):
        v = float(frame['metrics']['vmaf'])
        require(frame['frameNum'] == i and 0 <= v <= 100, f'Invalid VMAF at {i}')
        values.append(v)
    n = len(sizes)
    require(len(values) == info['frames'] == n and info['key_indices'] == keys
            and sum(sizes) == info['native_bytes'] and max(sizes) == info['peak_bytes']
            and isclose(8*FPS*sum(sizes)/1e6/n, info['mbps_at_30fps'])
            and isclose(fmean(values),info['mean_vmaf']) and pct(values,.05) == info['p05_vmaf'],
            'Replay record, packet trace or VMAF scores disagree')
    prefix = list(accumulate(sizes, initial=0))
    bits = [8*(x-y) for x,y in zip(prefix[FPS:],prefix)]
    rates = [x/1e6 for x in bits]
    good = sum(v > 90 for v in values)
    passed = 8*FPS*sum(sizes) < 4_500_000*n
    peak_ok = max(bits) < 6_000_000 if bits else None
    peak = bits.index(max(bits)) if bits else None
    record = dict(info, key_count=len(keys), p95_bytes=pct(sizes,.95),
                  peak_packet_index=sizes.index(max(sizes)), min_vmaf=min(values),
                  worst_index=values.index(min(values)), frames_above_90=good,
                  fraction_above_90=good/n, windows=len(bits),
                  max_30_mbps=max(rates) if bits else None,
                  p95_30_mbps=pct(rates,.95) if bits else None,
                  peak_window_start=peak, windows_at_or_above_6=sum(x>=6_000_000 for x in bits),
                  mean_below_4_5=passed, max_30_below_6=peak_ok,
                  rate_targets_met=(passed and peak_ok) if bits else None)
    return record, (sizes, set(keys), values, rates)


def baselines(root, count):
    saved = load(root/'results.json')
    ac, = (r['av2'] for r in saved['points'] if
           (r['av2']['limit'], r['av2']['ac_deadzone'], r['av2']['boost']) == (25,3,32))
    compare(saved['av1'], ac)
    for label, info, ivf, logs in (
            ('av1', saved['av1'], root/'AV01.ivf', root/'AV01'),
            ('ac', ac, root/AC/'stream.ivf', root/AC)):
        require(file_hash(ivf) == info['ivf_sha256'], f'Changed {label} baseline IVF')
        data = inspect_stream(ivf,info['codec'],count)
        yield label, summarize(info, logs/'scores.json', *data)


def plot(scene, results, series):
    """Each marker-free line spans the same clock and linear vertical scale."""
    styles = {'av1': ('Adaptive AV1', '#33699c'), 'ac': ('Previous AC AV2', '#c65025'),
              'candidate': ('Motion AV2', '#00755b')}
    rolling = bool(results['candidate']['windows'])
    lines = {k: r if rolling else [x*FPS*8e-6 for x in s] for k,(s,_,_,r) in series.items()}
    n = len(lines['candidate'])
    peak = max(6, max(map(max,lines.values())))
    step = ceil(peak/9)
    ceiling = step*ceil(peak/step)
    title = '30-frame rolling bitrate' if rolling else 'Per-picture equivalent rate'
    detail = ('Native packets including headers at 30 fps' if rolling else
              'Under 30 frames. No one-second windows available.')
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 480" role="img">',
           f'<title>{title} in Mb/s</title>', '<rect width="1080" height="480" fill="white"/>',
           '<g font-family="DejaVu Sans, sans-serif" font-size="15" fill="#183446">',
           f'<text x="34" y="35" font-weight="700" font-size="23">{title} (Mb/s) · {escape(scene)}</text>',
           f'<text x="34" y="61">{detail}</text>']
    def x(i):
        return 64+round(978*i/(n-1)) if n>1 else 553
    def y(rate):
        return 410-round(276*rate/ceiling)
    for rate in range(0, ceiling+1, step):
        svg.append(f'<path d="M64 {y(rate)}h978" stroke="#d6dfe8"/>')
        svg.append(f'<text x="51" y="{y(rate)+5}" text-anchor="end">{rate}</text>')
    if rolling:
        svg.append(f'<path d="M64 {y(6)}h978" stroke="#913750" stroke-dasharray="6 4"/>')
        svg.append('<path d="M786 56h40" stroke="#913750" stroke-width="2" stroke-dasharray="6 4"/>')
        svg.append('<text x="836" y="61" fill="#913750">6 Mb/s target</text>')
    for j,(k,values) in enumerate(lines.items()):
        name,color = styles[k]
        left = 34+j*340
        svg.append(f'<path d="M{left} 92h24" stroke="{color}" stroke-width="4"/>')
        svg.append(f'<text x="{left+35}" y="97">{name} · mean {results[k]["mbps_at_30fps"]:.3f}</text>')
        coords = ' '.join(f'{x(i)},{y(v)}' for i,v in enumerate(values))
        svg.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2.5" stroke-linejoin="round"/>')
        if n == 1:
            svg.append(f'<circle cx="{x(0)}" cy="{y(values[0])}" r="4" fill="{color}"/>')
    for i in sorted({round(j*(n-1)/5) for j in range(6)}):
        svg.append(f'<text x="{x(i)}" y="435" text-anchor="middle">{i+(FPS-1 if rolling else 0)}</text>')
    axis = 'Window ending index' if rolling else 'Picture index'
    svg.append(f'<text x="553" y="464" text-anchor="middle">{axis} (zero-based)</text></g></svg>')
    return '\n'.join(svg)+'\n'


def trace(path, series, count):
    with path.open('w',newline='') as f:
        out = csv.writer(f)
        out.writerow(['index']+[f'{k}_{field}' for k in series
                               for field in ('key','bytes','vmaf','mbps_30')])
        for i in range(count):
            row = [i]
            for sizes,keys,values,rates in series.values():
                row.extend([int(i in keys), sizes[i], values[i], rates[i+1-FPS] if i>=FPS-1 else ''])
            out.writerow(row)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--baseline', type=Path, help='Matched av2_quality_replay.py output')
    group.add_argument('--reference', type=Path, help='Raw-only 1920x1088 padded I420')
    p.add_argument('--candidate', required=True, type=Path, help='Directory with stream.ivf')
    p.add_argument('--output', required=True, type=Path, help='New or empty report directory')
    p.add_argument('--legacy', type=Path, help='Q80 AV02 IVF for the raw reference')
    p.add_argument('--av1', type=Path, help='Adaptive AV01 IVF for the raw reference')
    p.add_argument('--scene', help='Label for --reference')
    args = p.parse_args()
    if args.baseline and (args.av1 or args.legacy or args.scene):
        p.error('Additional IVFs and scene labels apply only to --reference')
    ref = args.reference or args.baseline/'reference.i420'
    count, extra = divmod(ref.stat().st_size, RAW_BYTES)
    require(count > 0 and not extra, 'Incomplete I420 source')
    candidate = args.candidate/'stream.ivf'
    sizes, keys = inspect_stream(candidate,'AV02',count)
    sibling = candidate.with_name('reference.i420')
    if sibling.exists() and not sibling.samefile(ref):
        require(file_hash(sibling) == file_hash(ref), 'Candidate source differs from scoring reference')
    reports, series = {}, {}
    scene = args.scene or ref.stem
    if args.baseline:
        for label, (record, data) in baselines(args.baseline,count):
            reports[label],series[label] = record,data
        scene = reports['av1']['scene']
    dest = args.output
    dest.mkdir(parents=True, exist_ok=True)
    require(not any(dest.iterdir()), 'Select an empty output folder')
    for label, codec, path in (('av1', 'AV01', args.av1), ('ac', 'AV02', args.legacy)):
        if not path:
            continue
        counts, anchors = inspect_stream(path, codec, count)
        with TemporaryDirectory(dir=dest) as tmp:
            work = Path(tmp)
            info = measure(work, ref, path, codec, count, scene=scene,
                           source='Supplied comparison stream', keys=anchors)
            reports[label], series[label] = summarize(info, work/'scores.json', counts, anchors)
    # measure() materializes the crop and one decode. Retain only the score log.
    with TemporaryDirectory(dir=dest) as tmp:
        work = Path(tmp)
        info = measure(work,ref,candidate,'AV02',count,scene=scene,source='Candidate AV2',keys=keys)
        for base in reports.values():
            for field in ('reference_sha256', 'visible_sha256', 'frames', 'model', 'vmaf_version'):
                require(info[field] == base[field], f'Mismatched comparison field {field}')
        if 'av1' in reports:
            compare(reports['av1'],info)
        provenance = args.candidate/'quality.json'
        if provenance.exists():
            original = load(provenance)
            for field in ('reference_sha256', 'decoded_visible_sha256', 'ivf_sha256'):
                require(info[field] == original[field], f'Candidate differs from model {field}')
        reports['candidate'],series['candidate'] = summarize(info,work/'scores.json',sizes,keys)
        (work/'scores.json').replace(dest/'scores.json')
    comparisons = {}
    for label in ('av1','ac'):
        if label not in reports:
            continue
        base = reports[label]
        comparisons[label] = dict(rate_change_pct=100*(sum(sizes)/base['native_bytes']-1),
                                  mean_vmaf_delta=info['mean_vmaf']-base['mean_vmaf'],
                                  p05_vmaf_delta=info['p05_vmaf']-base['p05_vmaf'],
                                  min_vmaf_delta=reports['candidate']['min_vmaf']-base['min_vmaf'])
    trace(dest/'frames.csv',series,count)
    (dest/'rates.svg').write_text(plot(scene,reports,series))
    result = dict(scene=scene,fps=FPS,frames=count,**reports,candidate_vs=comparisons)
    (dest/'results.json').write_text(json.dumps(result,indent=2)+'\n')
    for name,r in reports.items():
        print(name, 'mean_Mbps', round(r['mbps_at_30fps'],4), 'max_30_Mbps', r['max_30_mbps'],
              'mean_VMAF', round(r['mean_vmaf'],3), 'above_90', r['frames_above_90'], '/', count)


if __name__ == '__main__':
    main()
