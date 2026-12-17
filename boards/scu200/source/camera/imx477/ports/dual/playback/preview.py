#!/usr/bin/env python3
"""Make a local H.264 viewing copy of scored, aligned AV1 and AV2 RTL replays."""
import argparse
import csv
from hashlib import sha256
import json
from math import isclose
import os
from pathlib import Path
from statistics import fmean
import subprocess
import sys
from tempfile import TemporaryDirectory

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]/'host'))
from av2_benchmark import TICKS, VISIBLE_BYTES, decoder, ffmpeg, file_hash, latency, packets, require
from av2_monitor_view import _INK, _MINT, _MUTED, _SKY, _text
from dual_monitor_view import _picture
from dual_movie import _process, _transfer

SCENES = {'rockies-slow': 'Rocky Mountains   /   Slower motion',
          'rockies-fast': 'Rocky Mountains   /   Faster motion',
          'coast-slow': 'Washington coast   /   Slower motion',
          'coast-fast': 'Washington coast   /   Faster motion',
          'town': 'Calvillo   /   Town flyover'}
CODECS = ('AV01', 'AV02')


def metrics(folder, key, count):
    data = json.loads((folder/'results.json').read_text())
    with (folder/'timings.csv').open(newline='') as f:
        rows = [{k: int(v) for k, v in row.items()} for row in csv.DictReader(f)]
    require(data['scene'] == key and data['count'] == count and data['clock_hz'] == TICKS
            and [r['frame'] for r in rows] == list(range(count))
            and data['AV01']['reference_sha256'] == data['AV02']['reference_sha256'],
            f'{key} reference or timeline mismatch')
    for codec, tag in zip(CODECS, ('av1', 'av2')):
        info = data[codec]
        ivf = folder/f'{codec}.ivf'
        sizes = [len(p) for p in packets(ivf, codec, count)]
        scores = json.loads((folder/codec/'scores.json').read_text())['frames']
        end = latency((r['first_planar'] + r[tag+'_last_byte'])*1000/TICKS for r in rows)
        require(info['ivf_sha256'] == file_hash(ivf) and info['frames'] == count
                and sizes == [r[tag+'_packet_bytes'] for r in rows]
                and info['native_bytes'] == sum(sizes)
                and [s['frameNum'] for s in scores] == list(range(count))
                and isclose(fmean(s['metrics']['vmaf'] for s in scores), info['mean_vmaf'])
                and end == info['simulated_issue_to_entropy_ms']['last_byte'],
                f'{key} {codec} score or timing mismatch')
        yield info['mean_vmaf'], sum(sizes)*240e-6/count, end['p95'], info['decoded_visible_sha256']


def panel(title, source, values):
    canvas = np.full((528, 1280, 3), (36, 25, 17), np.uint8)
    canvas[:46] = (52, 37, 23)
    _text(canvas, 'RTL SIMULATION', 19, 29, .57, _SKY, 2)
    _text(canvas, title, 222, 30, .73, _INK, 2)
    _text(canvas, '1080p inputs   /   30 fps', 1010, 29, .57, _INK)
    for x, color, name, (score, rate, delay, _) in zip((0, 640), (_SKY, _MINT), ('AV1', 'AV2'), values):
        cv2.line(canvas, (x+20, 423), (x+20, 473), color, 4)
        _text(canvas, name, x+35, 461, .98, color, 2)
        for dx, label, number in ((124, 'MEAN VMAF', score), (274, 'NATIVE Mb/s', rate),
                                  (437, 'P95 LATENCY  ms', delay)):
            _text(canvas, label, x+dx, 435, .52, _MUTED)
            _text(canvas, f'{number:.2f}', x+dx, 470, .92, _INK, 2)
    canvas[488:] = (46, 33, 23)
    author = source['author'].encode('ascii', 'ignore').decode().strip()
    _text(canvas, f"{author}  /  Wikimedia Commons  /  {source['license']}", 18, 514, .52, _INK)
    _text(canvas, 'Scene metrics   /   Playback request to final entropy byte', 655, 514, .53, _INK)
    return canvas


def scene(folder, canvas, values, count, sink):
    av1 = [ffmpeg(), '-nostdin', '-v', 'error', '-xerror', '-c:v', 'libdav1d', '-threads', '2',
           '-i', folder/'AV01.ivf', '-vf', 'crop=1920:1080:0:0', '-fps_mode', 'passthrough',
           '-pix_fmt', 'yuv420p', '-f', 'rawvideo', 'pipe:1']
    av2 = [decoder(), '--i420', '--output-bit-depth=8', '--threads=2', '-o', '-', folder/'AV02.ivf']
    hashes = [sha256(), sha256()]
    frame = bytearray(VISIBLE_BYTES)
    with _process('AV1', av1) as left, _process('AV2', av2) as right:
        for i in range(count):
            for x, stream, digest in zip((0, 640), (left, right), hashes):
                _transfer(stream, frame, i)
                digest.update(frame)
                _picture(canvas[46:406, x:x+640], frame)
            canvas[42:46, :round(1280*(i+1)/count)] = _MINT
            _transfer(sink, canvas, i, write=True)
    require([h.hexdigest() for h in hashes] == [v[3] for v in values], 'Decoded picture hash mismatch')


def render(root, output):
    require(output.suffix.lower() == '.mp4' and not output.exists(), 'Choose a new MP4 path')
    manifest = json.loads((HERE/'clips.json').read_text())
    credits = ['Excerpts trimmed, scaled to paired previews, converted to 30 fps and re-encoded without audio.']
    jobs = []
    for key, title in SCENES.items():
        test = manifest['tests'][key]
        result = json.loads((root/key/'results.json').read_text())
        src, n = manifest[test['clip']], result['count']
        require(n in (30,120), 'Expected 30 or 120 pictures per shot')
        if n==30:
            require(result['variant']['adaptive'] and result['variant']['av2_key_qindex'] in (104,128),
                    'Expected adaptive drone profile')
            title = f"Q{result['variant']['av2_key_qindex']}   /   "+title
        if jobs:
            require(n==jobs[0][3], 'Mixed preview lengths')
        credit = ' | '.join(src[k] for k in ('title', 'author', 'source_url', 'license', 'license_url'))
        if src.get('publisher_url'):
            credit += ' | '+src['publisher_url']
        if credit not in credits:
            credits.append(credit)
        jobs.append((root/key, title, src, n, list(metrics(root/key, key, n))))
    cv2.setNumThreads(1)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as work:
        movie = Path(work)/'preview.mp4'
        base = [ffmpeg(), '-nostdin', '-v', 'error', '-xerror', '-filter_threads', '1']
        cmd = base + ['-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', '1280x528', '-framerate', '30',
                      '-i', 'pipe:0', '-vf', 'scale=out_color_matrix=bt709', '-colorspace', 'bt709',
                      '-c:v', 'libx264', '-threads', '4', '-preset', 'veryfast', '-crf', '17', '-g', '30',
                      '-maxrate', '5M', '-bufsize', '5M', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
                      '-metadata', 'comment='+'\n'.join(credits), movie]
        with _process('MP4', cmd, encode=True) as sink:
            for folder, title, src, n, values in jobs:
                scene(folder, panel(title, src, values), values, n, sink)
        check = base + ['-threads', '3', '-i', movie, '-progress', 'pipe:1', '-nostats', '-f', 'null', '-']
        progress = subprocess.check_output(check, text=True, timeout=90).splitlines()
        count = sum(job[3] for job in jobs)
        require(f'frame={count}' in progress and 'progress=end' in progress, 'Incomplete MP4')
        os.link(movie, output)
    print(f'{output}  {count} frames  {output.stat().st_size/1e6:.2f} MB')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path, help='Directory containing <scene>/results.json and decoder inputs')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    render(args.root, args.output)
