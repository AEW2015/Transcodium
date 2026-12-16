"""Make a local seekable MP4 from a matched AV2 hand-sweep comparison.

The player uses one stock decode since every visible sample agrees. Browser
preview bytes never enter the native rates. Inputs remain in the lab.
"""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'host'))
from av2_benchmark import VISIBLE_BYTES, decoder, ffmpeg, file_hash, packets, require
from av2_monitor_view import _CONVERT, _text

LIGHT = (253, 247, 235)
MUTED = (194, 171, 144)
ORANGE = (97, 177, 255)
MINT = (186, 232, 87)
BG = (35, 24, 15)
PANEL = (53, 38, 24)
GRID = (85, 64, 45)


def inputs(report, ivf):
    stats = json.loads((report/'results.json').read_text())
    with (report/'frames.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    a, b = stats['detail'], stats['prototype']
    require(b.get('adaptive') and stats['fps'] == 30 and b['frames'] == len(rows) >= 30,
            'Expected a scored adaptive recording')
    require(b['decoded_visible_sha256'] == a['decoded_visible_sha256'] and
            b['ivf_sha256'] == file_hash(ivf) and b['decoder_sha256'] == file_hash(decoder()),
            'Need identical visible pixels and the verified AVM decoder and stream')
    sizes = [len(data) for data in packets(ivf, 'AV02', len(rows))]
    require(sizes == [int(r['prototype_bytes']) for r in rows], 'Mismatched native packet sizes')
    for key, record in [('detail', a), ('prototype', b)]:
        lengths = [int(r[key+'_bytes']) for r in rows]
        rates = [sum(lengths[i-29:i+1])*8e-6 for i in range(29, len(rows))]
        require(sum(lengths) == record['native_bytes'] and
                [i for i,r in enumerate(rows) if int(r[key+'_key'])] == record['key_indices'] and
                all(abs(x-float(r[key+'_mbps_30'])) < 1e-8 for x,r in zip(rates, rows[29:], strict=True)),
                f'Inconsistent metrics for {key}')
    require(all(int(r['index']) == i and r['prototype_key'] == r['detail_key'] and
                r['prototype_vmaf'] == r['detail_vmaf'] for i,r in enumerate(rows)), 'Unpaired rows')
    return stats, rows


def plot(stats, rows):
    panel = np.full((720, 1280, 3), BG, np.uint8)
    panel[78:528, 856:1250] = PANEL
    title = 'Fourth' if stats['take'] == 'cam3' else stats['take'].title()
    _text(panel, 'AV2', 30, 49, .96, MINT, 2)
    _text(panel, f'{title} hand sweep    /    IMX477', 117, 48, .78, LIGHT, 2)
    _text(panel, 'REPLAY   /   1080p30', 953, 47, .68, MUTED)
    _text(panel, '30-frame rate    Mb/s', 30, 564, .60, LIGHT)
    _text(panel, 'Native AV2 bytes including headers', 825, 564, .57, MUTED)
    savings = -stats['prototype_vs_detail']['rate_change_pct']
    _text(panel, f'{savings:.1f}% fewer bits', 883, 125, .88, MINT, 2)
    _text(panel, 'Full take   /   Identical decoded pixels', 883, 157, .47, LIGHT)
    _text(panel, 'CURRENT PACKET', 883, 209, .45, MUTED)
    _text(panel, 'LAST 30', 1112, 209, .45, MUTED)
    _text(panel, 'VMAF   /   BOTH', 883, 448, .5, MUTED)
    _text(panel, 'FRAME', 1112, 448, .5, MUTED)
    # The complete trace stays visible when seeking. The cursor tracks
    # the final frame of the current rolling window.
    top = max(6, int(np.ceil(max(stats[k]['max_30_mbps'] for k in ('detail', 'prototype')))))
    x = np.rint(np.linspace(81, 1247, len(rows))).astype(int)
    def y(v):
        return 691 - round(100*v/top)
    for rate in [0, top//2, top]:
        _text(panel, str(rate), 35, y(rate)+6, .48, MUTED)
        cv2.line(panel, (81, y(rate)), (1247, y(rate)), GRID)
    for i,(key,color) in enumerate([('detail', ORANGE), ('prototype', MINT)]):
        _text(panel, key.upper() if i==0 else 'ADAPTIVE', 883, 246+95*i, .58, color, 2)
        points = np.array([(x[j],y(float(row[key+'_mbps_30'])))
                           for j,row in enumerate(rows) if j>=29], np.int32)
        cv2.polylines(panel, [points], False, color, 2, cv2.LINE_AA)
    return panel, x


def render(base, x, row, pixels):
    canvas = base.copy()
    raw = np.frombuffer(pixels, np.uint8)
    luma = raw[:2073600].reshape(1080, 1920)
    u,v = raw[2073600:].reshape(2, 540, 960)
    scaled = [cv2.resize(p, (800, 450), interpolation=cv2.INTER_AREA) for p in (luma,u,v)]
    canvas[78:528, 30:830] = cv2.transform(cv2.merge(scaled), _CONVERT)
    for i,(key,color) in enumerate([('detail', ORANGE), ('prototype', MINT)]):
        size = int(row[key+'_bytes'])
        label = f'{size / 1000:.2f} kB' if size >= 1000 else f'{size} B'
        rate = row[key+'_mbps_30']
        _text(canvas, label, 883, 289+95*i, .87, LIGHT, 2)
        _text(canvas, f'{float(rate):.3f}' if rate else '--', 1112, 289+95*i, .89, color, 2)
    _text(canvas, f"{float(row['detail_vmaf']):.2f}", 883, 495, 1.04, LIGHT, 2)
    _text(canvas, row['index'], 1112, 495, .92, LIGHT, 2)
    _text(canvas, 'KEY' if int(row['detail_key']) else 'INTER', 748, 48, .65, LIGHT, 2)
    cv2.line(canvas, (x,581), (x,703), LIGHT, 1, cv2.LINE_AA)
    return canvas


def export(report, ivf, output):
    stats, rows = inputs(report, ivf)
    base, cursor = plot(stats, rows)
    digest = sha256()
    cv2.setNumThreads(1)
    with TemporaryDirectory(dir=output.parent) as tmp:
        movie = Path(tmp)/'preview.mp4'
        cmd = [ffmpeg(), '-nostdin', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24',
               '-s', '1280x720', '-framerate', '30', '-i', 'pipe:0', '-c:v', 'libx264',
               '-threads', '2', '-preset', 'veryfast', '-crf', '17', '-g', '15',
               '-pix_fmt', 'yuv420p', '-movflags', '+faststart', movie]
        with subprocess.Popen([decoder(), '--rawvideo', '-o', '-', ivf], stdout=subprocess.PIPE) as reader:
            with subprocess.Popen(cmd, stdin=subprocess.PIPE) as writer:
                for x, row in zip(cursor, rows, strict=True):
                    frame = reader.stdout.read(VISIBLE_BYTES)
                    require(len(frame) == VISIBLE_BYTES, 'Incomplete AVM frame')
                    digest.update(frame)
                    writer.stdin.write(render(base, int(x), row, frame).tobytes())
                writer.stdin.close()
                require(not reader.stdout.read(1), 'Unexpected extra frame')
            require(writer.returncode == 0, 'Preview encode failed')
        require(reader.returncode == 0 and digest.hexdigest() == stats['prototype']['decoded_visible_sha256'],
                'Stock decode differs from the recorded comparison')
        movie.rename(output)
    print(f'AV2_PREVIEW_PASS {len(rows)} {stats["take"]} {output}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path, help='Output directory of compare_prototype.py')
    parser.add_argument('ivf', type=Path, help='Adaptive stream.ivf')
    parser.add_argument('output', type=Path, help='New local .mp4 file')
    args = parser.parse_args()
    if args.output.suffix != '.mp4' or args.output.exists():
        parser.error('Choose an unused .mp4 path')
    export(args.report, args.ivf, args.output)
