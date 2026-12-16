"""Plot both physical cam8 streams from one completed dual_capture.py chart run."""
import argparse
import json
from math import ceil, floor, isclose
from pathlib import Path
from statistics import fmean

from dual_capture import check_av2_headers, recorded_profile

CODECS = ('AV01', 'AV02')
COLORS = ('#155e99', '#b94313')


def check(ok, name):
    if not ok:
        raise ValueError(name)


def read(folder):
    run = json.loads((folder/'results.json').read_text())
    manifest = json.loads((folder/'capture.json').read_text())
    check(run['format'] == 'CPR8' and run['source'] == 'J31 cam8 FPGA'
          and run['profile'] == recorded_profile(manifest)
          and run['scene'] == 'chart' and run['count'] == 500
          and run['supplied_image_sha256'] == manifest['supplied_image_sha256'],
          'Expected scored physical cam8 chart')
    a, b = (manifest['rows'][c] for c in CODECS)
    check_av2_headers(folder, run['profile'], b)
    check(len(a) == len(b) == 500 and all(x['sensor_id'] == a[0]['sensor_id'] + i
          and all(x[k] == y[k] for k in ('sensor_id','ticks','raw_sha256','key'))
          for i,(x,y) in enumerate(zip(a,b))), 'Unpaired records or different key schedules')
    check(all(run['AV01'][k] == run['AV02'][k] for k in
              ('model','vmaf_version','reference_sha256','visible_sha256')), 'Different scoring inputs')
    keys = [i for i,r in enumerate(a) if r['key']]
    rates, scores, means = [], [], []
    for codec in CODECS:
        rec = run[codec]
        rows = manifest['rows'][codec]
        size = [r['packet_bytes'] for r in rows]
        check(keys == rec['key_indices'] and len(keys) == 5 and sum(size) == rec['native_bytes'],
              'Unexpected key schedule or native length')
        rates.append([sum(size[i-29:i+1])*8e-6 for i in range(29,len(size))])
        frames = json.loads((folder/codec/'scores.json').read_text())['frames']
        check([f['frameNum'] for f in frames] == list(range(500)), 'Missing VMAF scores')
        scores.append([f['metrics']['vmaf'] for f in frames])
        check(isclose(fmean(scores[-1]),rec['mean_vmaf']), 'VMAF mean mismatch')
        means.append(fmean(size)*240e-6)
    return rates, scores, means, keys, a[0]['sensor_id'], a[-1]['sensor_id']


def plot(folder):
    rates, scores, means, keys, first, last = read(folder)
    s = ['<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="464" viewBox="0 0 1160 464" role="img">',
         '<title>Static chart on SCU200. Dual hardware bitrate and VMAF by picture.</title>',
         '<rect width="1160" height="464" fill="white"/>',
         '<g font-family="DejaVu Sans, sans-serif" fill="#152f42" font-size="15">']

    def text(x,y,value,size=15,bold=False,anchor='start'):
        s.append(f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" '
                 f'font-weight="{700 if bold else 400}">{value}</text>')

    text(32,35,'SCU200   /   AV1 and AV2 on the same static chart',24,True)
    text(32,62,f'J31 IMX477   ·   cam8 FPGA   ·   1920 × 1080   ·   500 paired pictures   ·   Sensor IDs {first}–{last}')
    text(1125,62,'K = shared keyframe',anchor='end')
    for j, series in enumerate((rates,scores)):
        left = 61 + j*576
        low = floor(min(map(min,series))) if j else 0
        high = max(low+1, ceil(max(map(max,series))))
        text(left,106,('Rolling bitrate  (Mb/s)','VMAF per picture')[j],19,True)
        text(left,133,'Clip mean')
        for c,color in enumerate(COLORS):
            x = left+112+c*170
            value = means[c] if not j else fmean(scores[c])
            s.append(f'<path d="M{x} 128h23" stroke="{color}" stroke-width="4"/>')
            text(x+32,133,f'AV{c+1}   {value:.3f}',16,True)
        for tick in range(low,high+1):
            y = 393-round(231*(tick-low)/(high-low))
            s.append(f'<path d="M{left} {y}h484" stroke="#d2dde4"/>')
            text(left-10,y+5,tick,anchor='end')
        for index in keys:
            x = left+round(index*484/499)
            s.append(f'<path d="M{x} 162v231" stroke="#859aaa" stroke-dasharray="4 4"/>')
            text(x,416,f'K{index}',14,True,'middle')
        for color,values in zip(COLORS,series):
            points = []
            for i,value in enumerate(values,500-len(values)):
                check(low <= value <= high,'Data outside chart scale')
                x = left+round(i*484/499)
                y = 393-round(231*(value-low)/(high-low))
                if len(points)>=2 and points[-1][1] == points[-2][1] == y:
                    points.pop()
                points.append((x,y))
            xy = ' '.join(f'{x},{y}' for x,y in points)
            s.append(f'<polyline points="{xy}" stroke="{color}" stroke-linejoin="round" '
                     f'fill="none" stroke-width="{2 if not j else 1.6}"/>')
    text(580,449,'Picture index 0–499   ·   Rate covers 30 native packets ending at each index, starting at 29   ·   VMAF v0.6.1',14,anchor='middle')
    return '\n'.join(s+['</g></svg>'])+'\n'


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('capture', type=Path)
    p.add_argument('output', type=Path)
    args = p.parse_args()
    args.output.write_text(plot(args.capture))
