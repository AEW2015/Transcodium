#!/usr/bin/env python3
"""Export a scored dual replay as a silent H.264 viewing copy without raw files."""
import argparse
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
sys.path.insert(0, str(HERE.parents[3] / 'host'))
from av2_benchmark import MODEL, VISIBLE_BYTES, decoder, ffmpeg, file_hash, packets, require
from av2_monitor_view import _INK, _MINT, _MUTED, _SKY, _text
from drone_profiles import FIXED, LABELS
from dual_monitor_view import _picture
from dual_movie import _process, _transfer

CODECS = ('AV01', 'AV02')
FPS = 30
HEADER = 64


def _timeline(folder, capture, report, codec):
    """Use the native IVF payloads and 1080p scores, independent of the MP4."""
    count, rows = capture['count'], capture['rows'][codec]
    info, ivf = report[codec], folder / f'{codec}.ivf'
    scores = json.loads((folder / codec / 'scores.json').read_text())['frames']
    require(info['codec'] == codec and info['frames'] == len(scores) == len(rows) == count
            and info['model'] == MODEL and info['ivf_sha256'] == file_hash(ivf),
            f'{codec} stream and score report disagree')
    cumulative = [0]
    samples = []
    for i, packet in enumerate(packets(ivf, codec, count)):
        value = float(scores[i]['metrics']['vmaf'])
        require(scores[i]['frameNum'] == i and 0 <= value <= 100 and
                len(packet) == rows[i]['packet_bytes'] and sha256(packet).hexdigest() == rows[i]['packet_sha256'],
                f'{codec} score or native packet mismatch at frame {i}')
        cumulative.append(cumulative[-1] + len(packet))
        # Warm up on the available prefix, then keep exactly one second.
        n = min(i+1, FPS)
        rate = (cumulative[-1] - cumulative[i+1-n]) * 8 * FPS / (n * 1e6)
        samples.append((rate, value))
    require(cumulative[-1] == info['native_bytes'] and
            isclose(fmean(v for _, v in samples), info['mean_vmaf'], abs_tol=1e-6),
            f'{codec} bitrate or score total mismatch')
    return samples


def _header(bar, label, title, credit, index, count, metrics, names=('AV1', 'AV2')):
    bar[:] = (36, 25, 17)
    bar[:26] = (52, 37, 23)
    _text(bar, label, 17, 19, .51, _SKY, 2)
    _text(bar, title, 225, 19, .54, _INK)
    _text(bar, f'Frame index  {index} / {count-1}', 490, 19, .51, _INK)
    _text(bar, credit, 793, 19, .49, _MUTED)
    _text(bar, '30 fps', 1202, 19, .49, _INK)
    for x, name, color, (rate, value) in zip((0, 640), names, (_SKY, _MINT), metrics):
        bar[32:57, x+17:x+21] = color
        _text(bar, name, x+31, 53, .76, color, 2)
        _text(bar, '1 s rate', x+179, 51, .51, _MUTED)
        _text(bar, f'{rate:.2f}', x+256, 53, .78, _INK, 2)
        _text(bar, 'Mb/s', x+351, 51, .55, _MUTED)
        _text(bar, 'VMAF v0', x+435, 51, .51, _MUTED)
        _text(bar, f'{value:.2f}', x+522, 53, .78, _INK, 2)
        bar[-3:, x:x+round(640*(index+1)/count)] = color


def render(folder, output=None, *, expect_profile=None):
    """Return the new MP4 path after validating both decodes and the exported frame count."""
    folder = Path(folder)
    output = folder / 'preview.mp4' if output is None else Path(output)
    require(output.suffix.lower() == '.mp4' and not output.exists(), 'Choose a new MP4 path')
    capture = json.loads((folder / 'capture.json').read_text())
    report = json.loads((folder / 'results.json').read_text())
    count, scene = capture['count'], capture['scene']
    require(count > 0 and all(capture[k] == report[k] for k in ('source', 'scene', 'count', 'profile'))
            and report['AV01']['reference_sha256'] == report['AV02']['reference_sha256'],
            'Mismatched capture and scoring run')
    hardware = capture['source'] == 'SCU200 yuy8 LPDDR5 replay'
    profile = capture['profile'] if hardware else None
    require(not hardware or profile in LABELS, 'Unsupported hardware profile')
    require(expect_profile is None or profile == expect_profile, 'Unexpected replay profile')
    names = ('AV1 EVENT', 'AV2 PILOT') if profile == FIXED else ('AV1', 'AV2')
    timelines = [_timeline(folder, capture, report, key) for key in CODECS]
    for i, (a, b) in enumerate(zip(capture['rows']['AV01'], capture['rows']['AV02'])):
        require(not hardware or a['profile'] == b['profile'] == profile, f'Mixed profiles at index {i}')
        require(a['sensor_id'] == b['sensor_id'] == i+1 and a['ticks'] == b['ticks']
                and a['raw_sha256'] == b['raw_sha256'], f'Unpaired capture at index {i}')

    manifest = json.loads((HERE.parent / 'clips.json').read_text())
    clip = manifest['tests'].get(scene, {}).get('clip', scene)
    src = manifest[clip]
    title = src['short_title']
    label = 'RTL SIMULATION'
    if hardware:
        label = f'SCU200 / {LABELS[profile]}'
    author = src['author'].encode('ascii', 'ignore').decode().strip()
    credit = f"{author}  /  {src.get('platform', 'Wikimedia')}  /  {src['license'].removesuffix(' Unported')}"
    attribution = ' | '.join(src[k] for k in ('title', 'author', 'source_url', 'license', 'license_url'))
    attribution += '\nSilent paired preview scaled and re-encoded at 30 fps, with native bitrate and VMAF overlays.'
    # Pair the new profile labels with the exact scored recording in watch.py.
    if profile == FIXED:
        attribution += '\nSCU200 results ' + file_hash(folder / 'results.json')
    base = [ffmpeg(), '-nostdin', '-v', 'error', '-xerror', '-filter_threads', '1']
    av1 = base + ['-c:v', 'libdav1d', '-threads', '2', '-i', folder / 'AV01.ivf',
                  '-vf', 'crop=1920:1080:0:0', '-fps_mode', 'passthrough', '-pix_fmt', 'yuv420p',
                  '-f', 'rawvideo', 'pipe:1']
    av2 = [decoder(), '--i420', '--output-bit-depth=8', '--threads=2', '-o', '-', folder / 'AV02.ivf']
    canvas = np.empty((HEADER+360, 1280, 3), np.uint8)
    frame = bytearray(VISIBLE_BYTES)
    hashes = [sha256(), sha256()]
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        movie = Path(tmp) / 'preview.mp4'
        encode = base + ['-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'1280x{HEADER+360}',
                         '-framerate', str(FPS), '-i', 'pipe:0', '-vf', 'scale=out_color_matrix=bt709',
                         '-colorspace', 'bt709', '-c:v', 'libx264', '-threads', '4', '-preset', 'fast',
                         '-b:v', '900k', '-maxrate', '1100k', '-bufsize', '1800k', '-g', '60',
                         '-pix_fmt', 'yuv420p', '-movflags', '+faststart', '-metadata',
                         f'title={label} / {title} / {names[0]} and {names[1]}', '-metadata', f'comment={attribution}', movie]
        with (_process('AV1', av1) as left, _process('AV2', av2) as right,
              _process('MP4', encode, encode=True) as sink):
            for i, metrics in enumerate(zip(*timelines)):
                for x, stream, digest in zip((0, 640), (left, right), hashes):
                    _transfer(stream, frame, i)
                    digest.update(frame)
                    _picture(canvas[HEADER:, x:x+640], frame)
                _header(canvas[:HEADER], label, title, credit, i, count, metrics, names)
                _transfer(sink, canvas, i, write=True)
        for codec, digest in zip(CODECS, hashes):
            require(digest.hexdigest() == report[codec]['decoded_visible_sha256'],
                    f'{codec} decoded pixels differ from the VMAF run')
        check = base + ['-threads', '2', '-i', movie, '-fps_mode', 'passthrough', '-progress', 'pipe:1',
                        '-nostats', '-f', 'null', '-']
        progress = subprocess.check_output(check, text=True, timeout=30+count/10).splitlines()
        require(f'frame={count}' in progress and 'progress=end' in progress, 'Incomplete MP4')
        os.link(movie, output)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='Run directory after score.py')
    parser.add_argument('output', type=Path, nargs='?', help='New MP4 path (default RUN/preview.mp4)')
    parser.add_argument('--expect-profile', type=lambda s: int(s, 0), choices=LABELS, metavar='ID',
                        help='Require this hardware CPR8 ID, e.g. 0x80380a80')
    args = parser.parse_args()
    movie = render(args.folder, args.output, expect_profile=args.expect_profile)
    print(f'{movie}  {movie.stat().st_size/1e6:.2f} MB')
