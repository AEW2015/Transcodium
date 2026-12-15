"""Compare temporal packet variability on verified pairs using one 30 Hz clock."""
import argparse
import csv
from hashlib import sha256
from itertools import accumulate
import json
from pathlib import Path
from statistics import fmean, pstdev
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'host'))
from av2_benchmark import crop, file_hash, packets, RAW_BYTES, require
from av2_packet import packet

CAM7 = {'chart': 'ac-500', 'high_gain': 'ac-dim',
        'exposure_step': 'ac-switch', 'color_bars': 'ac-bars'}
CAM6 = ('chart', 'high_gain', 'motion')
FPS = 30


def load(path):
    return json.loads(path.read_text())


def inputs(path, count, records, metadata):
    """Check the complete ordered pixels, including the cropped scoring input."""
    padded, visible = sha256(), sha256()
    with path.open('rb') as src:
        for i in range(count):
            data = src.read(RAW_BYTES)
            if records:
                require(sha256(data).hexdigest() == records[i]['raw_sha256'],
                        f'Picture hash mismatch at {i}')
            padded.update(data)
            visible.update(crop(data))
        require(not src.read(1), 'Extra source pictures')
    for record in metadata:
        require(record['frames'] == count and record['reference_sha256'] == padded.hexdigest()
                and record['visible_sha256'] == visible.hexdigest(), 'Unmatched camera input')
    return padded.hexdigest()


def sizes(path, metadata, records=None, native_sha=None):
    """One native payload per picture. Validate IVF timing and refresh positions."""
    codec, count = metadata['codec'], metadata['frames']
    require(file_hash(path) == metadata['ivf_sha256'], f'Unexpected {codec} bitstream')
    values, keys = [], []
    native = sha256()
    for i, payload in enumerate(packets(path, codec, count)):
        # The encoder's fixed AV1 and AV2 sequence headers appear at each key.
        key = payload.startswith(bytes.fromhex('12000a' if codec == 'AV01' else '01081604'))
        if records:
            r = records[i]
            require(r['key'] == key and r['packet_bytes'] == len(payload)
                    and sha256(payload).hexdigest() == r['packet_sha256'], f'Bad packet {i}')
        native.update(payload)
        values.append(len(payload))
        if key:
            keys.append(i)
    if native_sha:
        require(native.hexdigest() == native_sha, 'Native packet digest mismatch')
    require(keys == metadata['key_indices'] and keys[0] == 0, 'Key schedule mismatch')
    require(sum(values) == metadata['native_bytes'], 'Total payload mismatch')
    return values, set(keys)


def distribution(values, scale=1):
    avg = fmean(values)
    sigma = pstdev(values)
    result = dict(min=min(values), mean=avg, p95=sorted(values)[(95*len(values)-1)//100],
                  max=max(values), span=max(values)-min(values), sd=sigma)
    return {k: round(v*scale, 6) for k,v in result.items()} | dict(cv_pct=round(100*sigma/avg, 4))


def statistics(data):
    values, keys = data
    require(len(values) >= FPS and 0 < len(keys) < len(values), 'Need 30 pictures and both types')
    key = [v for i,v in enumerate(values) if i in keys]
    inter = [v for i,v in enumerate(values) if i not in keys]
    cumulative = list(accumulate(values, initial=0))
    windows = [x-y for x,y in zip(cumulative[FPS:], cumulative)]
    # Between-group sum of squares divided by total. A descriptive measure
    # of how strongly key vs inter separates sizes in this particular clip.
    mean = fmean(values)
    between = sum(len(g)*(fmean(g)-mean)**2 for g in (key,inter))
    total = sum((v-mean)**2 for v in values)
    result = dict(mean_mbps=round(mean*FPS*8e-6, 6), packet_bytes=distribution(values),
                  key_count=len(key), key_bytes=distribution(key), inter_bytes=distribution(inter),
                  key_payload_pct=round(100*sum(key)/sum(values), 4),
                  between_type_variance_pct=round(100*between/total, 4) if total else None,
                  rolling_mbps=distribution(windows, 8e-6))
    return result, windows


def compare(label, first, second, ref_sha, trace):
    require(len(first[0]) == len(second[0]), 'Mismatched picture count')
    a, w1 = statistics(first)
    b, w2 = statistics(second)
    # Monotone Annex B payload lengths. The 32 KiB test in av2_stream.sv
    # counts only tile bytes and acts on the following picture.
    threshold = len(packet(bytes(32768), 1, ac=True))
    b['refresh_after_large_inter'] = sum(i > 0 and i-1 not in second[1] and
                                         second[0][i-1] >= threshold for i in second[1])
    if trace is not None:
        for i,(x,y) in enumerate(zip(first[0], second[0])):
            j = i+1-FPS
            trace.append([label, i, int(i in first[1]), x, int(i in second[1]), y,
                             *([f'{w1[j]*8e-6:.6f}', f'{w2[j]*8e-6:.6f}'] if j>=0 else ['',''])])
    return dict(frames=len(first[0]), reference_sha256=ref_sha, av1=a, av2=b,
                av2_smaller_packets=sum(y<x for x,y in zip(first[0],second[0])),
                av2_smaller_windows=sum(y<x for x,y in zip(w1,w2)))


def camera_pairs(base, trace):
    report = load(HERE/'av2-quality-hardware.json')['paired']
    for name,folder in CAM7.items():
        root = base/folder
        first, second = (report[name][key] for key in ('av1','av2'))
        capture = load(root/'capture.json')
        rows = capture['frames']
        n = len(rows)
        require(capture['layout'] == 3 and n > 0 and not second['missing_ids']
                and all(r['sensor_id'] == second['first_id']+i and (not i or r['ticks'] > rows[i-1]['ticks'])
                        for i,r in enumerate(rows)), 'Incomplete cam7 capture')
        sha = inputs(root/'reference.i420', n, rows, (first, second))
        av1 = sizes(root/'adaptive-av1/combined/output.ivf', first)
        av2 = sizes(root/'av2.ivf', second, rows)
        label = f'cam7_{name}'
        yield label, compare(label, av1, av2, sha, trace)


def archive_pairs(base, rtl_prefix, trace):
    rtl = load(HERE/'av2-quality-rtl.json')
    verified = load(HERE/'av2-quality.json')['paired']
    for name in CAM6:
        root = base/name
        run = load(root/'results.json')
        first = run['av1']
        second, = (row['av2'] for row in run['points']
                   if (row['av2']['limit'], row['av2']['ac_deadzone'], row['av2']['boost']) == (25,3,32))
        archived, = run['archives']
        require(not archived['start'] and not archived['summary']['missing_ids']
                and archived['summary']['native_bytes'] == first['native_bytes'], 'Bad cam6 replay')
        sha = inputs(root/'reference.i420', first['frames'], None, (first,second,archived['summary']))
        require(rtl[name]['timed'] and all(rtl[name][k] == second[k]
                for k in ('frames','key_indices','reference_sha256','ivf_sha256','decoded_visible_sha256')),
                'No matching timed RTL replay')
        require(sha == verified[name]['padded_sha256'], 'Wrong archived recording')
        av1 = sizes(root/'AV01.ivf', first, native_sha=verified[name]['cam6']['native_sha256'])
        av2 = sizes(Path(f'{rtl_prefix}-{name}')/'stream.ivf', second,
                    native_sha=verified[name]['ac']['l25-d3-b32']['native_sha256'])
        label = f'cam6_{name}'
        yield label, compare(label, av1, av2, sha, trace)


def plot(path, trace):
    """Two linear axes, each starting at zero. Keep the graphic dependency-free."""
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1140 380" role="img">',
           '<title>Rolling native bitrate on matched IMX477 chart and motion clips</title>',
           '<rect width="1140" height="380" fill="#fff"/>',
           '<g font-family="DejaVu Sans, sans-serif" font-size="15" fill="#182f43">']
    colors = ('#185e98', '#c94a15')
    for j, (label, title, source, ymax) in enumerate([
            ('cam7_chart', 'Static chart', 'AV1 model and AV2 FPGA', 3),
            ('cam6_motion', 'Motion', 'AV1 FPGA and AV2 simulated RTL', 8)]):
        rows = [row for row in trace if row[0] == label and row[6] != '']
        left = 55 + j*560
        svg.append(f'<text x="{left}" y="32" font-size="21" font-weight="bold">{title}</text>')
        svg.append(f'<text x="{left}" y="57">{source}</text>')
        for k, codec in enumerate(('AV1', 'AV2')):
            x = left+320+85*k
            svg.append(f'<path d="M{x} 26h23" stroke="{colors[k]}" stroke-width="4"/>')
            svg.append(f'<text x="{x+30}" y="32">{codec}</text>')
        for tick in range(0,ymax+1,1 if j == 0 else 2):
            y = 300-210*tick//ymax
            svg.append(f'<path d="M{left} {y}h480" stroke="#d2dce4"/>')
            svg.append(f'<text x="{left-10}" y="{y+5}" text-anchor="end">{tick}</text>')
        for end in (30,120,240,360,480):
            x = left+round((end-30)*480/470)
            svg.append(f'<text x="{x}" y="326" text-anchor="middle">{end}</text>')
        for k, color in enumerate(colors):
            points = []
            for i,row in enumerate(rows):
                rate = float(row[6+k])
                require(0 <= rate <= ymax, 'Raise plot axis limit')
                x,y = left+round(i*480/470), 300-round(210*rate/ymax)
                if len(points)>=2 and points[-2][1] == points[-1][1] == y:
                    points.pop()
                points.append((x,y))
            coords = ' '.join(f'{x},{y}' for x,y in points)
            svg.append(f'<polyline points="{coords}" stroke="{color}" fill="none" '
                       'stroke-linejoin="round" stroke-width="2.5"/>')
    svg.append('<text x="570" y="363" text-anchor="middle">Native Mb/s over 30 frames, '
               'by ending frame number (1–500)</text></g></svg>')
    path.write_text('\n'.join(svg)+'\n')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cam7', required=True, type=Path, help='Root of ac-500, ac-dim, ac-switch and ac-bars')
    p.add_argument('--archive', required=True, type=Path, help='AC replay root')
    p.add_argument('--rtl-prefix', required=True, type=Path, help='Prefix of timed RTL folders before -SCENE')
    p.add_argument('--csv', type=Path, help='Optional aligned packet sizes and complete windows')
    p.add_argument('--svg', type=Path, help='Optional two-panel rolling-rate plot')
    args = p.parse_args()
    trace = [['scene','index','av1_key','av1_bytes','av2_key','av2_bytes',
              'av1_30_mbps','av2_30_mbps']] if args.csv or args.svg else None
    result = dict(fps=FPS, packets_per_window=FPS, scenes={})
    for source in (camera_pairs(args.cam7, trace), archive_pairs(args.archive,args.rtl_prefix,trace)):
        for label,record in source:
            result['scenes'][label] = record
    if args.csv:
        with args.csv.open('w',newline='') as out:
            csv.writer(out).writerows(trace)
    if args.svg:
        plot(args.svg, trace)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
