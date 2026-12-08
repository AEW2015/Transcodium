#!/usr/bin/env python3
"""Measure the existing HawkEye decode and scale RTL against private ProRes LT."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess

import numpy as np


HERE = Path(__file__).resolve().parent
QUARTUS = HERE.parents[1] / 'quartus'
W, H = 3840, 2160
UHDSIZE = W * H * 4
HDSIZE = W * H * 3 // 8
BASE_MODULES = ['prores_uhd_parser', 'prores_coefficients', 'prores_idct8_1d', 'prores_idct8x8',
                'prores_plane_decode', 'prores_frame_decode_worker', 'prores_frame_decode']
SCALE_MODULES = ['prores_nv12', 'prores_half_nv12_columns', 'prores_frame_half_nv12']
ROUTES = {'p1': 'prores-av1-1080p-native-write-range-v6', 'p4': 'prores-hevc-1080p-native-duplex'}
TESTBENCH = HERE / 'prores_frame_decode_tb.cpp'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def scaled_reference(frame):
    """Independently model the two rounded stages and planar-to-NV12 order."""
    samples = np.frombuffer(frame, dtype='<u2')
    y = samples[:W*H].reshape(H, W)
    cb = samples[W*H:W*H + W*H//2].reshape(H, W//2)
    cr = samples[W*H + W*H//2:].reshape(H, W//2)
    chroma = [np.clip((plane[::2] + plane[1::2] + 4) >> 3, 16, 240) for plane in (cb, cr)]
    planes = [np.clip((y + 2) >> 2, 16, 235), *chroma]
    planes = [(p[::2, ::2] + p[1::2, ::2] + p[::2, 1::2] + p[1::2, 1::2] + 2) >> 2 for p in planes]
    uv = np.stack(planes[1:], axis=-1)
    return planes[0].astype('uint8').tobytes() + uv.astype('uint8').tobytes()


def measure_references(packets, reference, output, count):
    entries = []
    cursor = 0
    decoded = hashlib.sha256()
    for frame in range(count):
        size = int.from_bytes(packets[cursor:cursor+4], 'big')
        packet = packets[cursor:cursor+size]
        if size <= 28 or len(packet) != size or packet[4:8] != b'icpf':
            raise ValueError(f'Invalid original ProRes packet {frame}')
        picture = reference.read(UHDSIZE)
        if len(picture) != UHDSIZE:
            raise ValueError(f'Incomplete UHD comparison frame {frame}')
        decoded.update(picture)
        hd = scaled_reference(picture)
        output.write(hd)
        entries.append({'frame': frame, 'packet_sha256': hashlib.sha256(packet).hexdigest(), 'offset': cursor,
                        'bytes': size, 'scaled_reference_sha256': hashlib.sha256(hd).hexdigest()})
        cursor += size
    if cursor != len(packets) or reference.read(1):
        raise ValueError('Original ProRes payload or reference has trailing bytes')
    return entries, decoded.hexdigest()


def prepare(work, clip, ffmpeg, count, hd_only=False):
    work.mkdir(parents=True)
    payload, raw = work/'input.prores', work/'ffmpeg-uhd.yuv'
    ff = [ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-cpuflags', '0', '-threads', '1', '-i', clip,
          '-map', '0:v:0', '-frames:v', str(count)]
    subprocess.run(ff + ['-c:v', 'copy', '-f', 'data', payload], check=True)
    command = ff + ['-fps_mode', 'passthrough', '-pix_fmt', 'yuv422p10le', '-f', 'rawvideo']
    packets = payload.read_bytes()
    scaled = work/'reference-1080p.nv12'
    with scaled.open('wb') as output:
        if hd_only:
            with subprocess.Popen(command + ['pipe:1'], stdout=subprocess.PIPE) as decoder:
                try:
                    entries, uhd_sha256 = measure_references(packets, decoder.stdout, output, count)
                finally:
                    decoder.stdout.close()
                if decoder.wait():
                    raise subprocess.CalledProcessError(decoder.returncode, decoder.args)
        else:
            subprocess.run(command + [raw], check=True)
            with raw.open('rb') as reference:
                entries, uhd_sha256 = measure_references(packets, reference, output, count)
    result = {'clip_sha256': digest(clip), 'demuxed_packet_sha256': digest(payload),
              'uhd_reference_sha256': uhd_sha256, 'hd_reference_sha256': digest(scaled), 'frames': entries}
    (work/'fixture.json').write_text(json.dumps(result, indent=2)+'\n')


def run(work, verilator, route, mode, jobs=2):
    fixture_file = work/'fixture.json'
    fixture = json.loads(fixture_file.read_text())
    out = work/f'{route}-{mode}'
    out.mkdir()
    hd = mode == 'hd'
    name = 'prores_frame_half_nv12' if hd else 'prores_frame_decode'
    recipe = QUARTUS / ROUTES[route]
    manifest = json.loads((recipe/'manifest.json').read_text())
    reader = runpy.run_path(str(QUARTUS/'prepare.py'))
    sources = reader['checked_sources'](recipe, manifest, json.loads((QUARTUS/'prores-hevc-1080p/manifest.json').read_text()))
    module_names = BASE_MODULES + (SCALE_MODULES if hd else [])
    rtl = [sources[f'codec-rtl/{mod}.sv'] for mod in module_names]
    build = out/'obj'
    env = dict(os.environ)
    share = verilator.parents[1]/'share/verilator'
    if share.is_dir():
        env.setdefault('VERILATOR_ROOT', str(share))
        env.setdefault('VERILATOR_BIN', '../../bin/verilator_bin')
    flags = ['-CFLAGS', '-DPRORES_HD_TEST'] if hd else ["-GOVERLAP=1'b1"]
    command = [verilator, '--cc', '--exe', '--build', '-j', str(jobs), '--Mdir', build, '--top-module', name,
               *flags, *rtl, TESTBENCH]
    with (out/'build.log').open('wb') as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    cases = out/'cases.txt'
    payload = work/'input.prores'
    raw = work/('reference-1080p.nv12' if hd else 'ffmpeg-uhd.yuv')
    if digest(payload) != fixture['demuxed_packet_sha256'] or digest(raw) != fixture[f'{mode}_reference_sha256']:
        raise ValueError('Prepared ProRes LT packets or reference surface changed')
    with cases.open('w') as commands:
        for entry in fixture['frames']:
            index = entry['frame']
            size = HDSIZE if hd else UHDSIZE
            print(f'blackmagic_lt_{index}', payload.name, entry['offset'], entry['bytes'],
                  raw.name, index * size, 0, size if hd else size // 2, -1, file=commands)
    capture = out/'rtl-1080p.nv12'
    replay = [build/f'V{name}', cases, *([capture] if hd else [])]
    with (out/'replay.log').open('wb') as log:
        subprocess.run(replay, cwd=work, stdout=log, stderr=subprocess.STDOUT, check=True)
    rows = (out/'replay.log').read_text().splitlines()
    assert len(rows) == 2 * len(fixture['frames'])
    if hd:
        assert digest(capture) == fixture['hd_reference_sha256']
    receipt = {'scope': 'joined HawkEye ProRes decode and scaler RTL' if hd else 'HawkEye 10-bit ProRes decoder RTL',
               'route_recipe': ROUTES[route], 'route_manifest_sha256': digest(recipe/'manifest.json'),
               'fixture_sha256': digest(fixture_file), 'frames': len(fixture['frames']),
               'software_reference_only': True, 'rtl_sha256': {p.name: digest(p) for p in rtl},
               'testbench_sha256': digest(TESTBENCH), 'observations': rows, 'capture_sha256': digest(capture) if hd else None}
    (out/'result.json').write_text(json.dumps(receipt, indent=2)+'\n')
    print(out/'result.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path, help='Private directory for compressed packets, comparison data, and logs')
    commands = parser.add_subparsers(dest='command', required=True)
    prepare_command = commands.add_parser('prepare')
    prepare_command.add_argument('clip', type=Path, help='Original ProRes LT MOV, kept unmodified')
    prepare_command.add_argument('--count', type=int, default=2)
    prepare_command.add_argument('--ffmpeg', default='ffmpeg')
    prepare_command.add_argument('--hd-only', action='store_true', help='stream the UHD comparison without retaining it')
    replay = commands.add_parser('run')
    replay.add_argument('route', choices=ROUTES)
    replay.add_argument('mode', choices=['uhd', 'hd'])
    replay.add_argument('--verilator', default='verilator')
    replay.add_argument('--jobs', default=2, type=int)
    args = parser.parse_args()
    if args.command == 'prepare':
        if args.count < 1:
            parser.error('--count must be positive')
        prepare(args.work.resolve(), args.clip.resolve(strict=True), args.ffmpeg, args.count, args.hd_only)
    else:
        if args.jobs < 1:
            parser.error('--jobs must be positive')
        tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
        run(args.work.resolve(), tool, args.route, args.mode, args.jobs)


if __name__ == '__main__':
    main()
