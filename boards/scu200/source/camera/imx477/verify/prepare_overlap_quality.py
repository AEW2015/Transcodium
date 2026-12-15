#!/usr/bin/env python3
"""Prepare a nominal-rate scoring/replay view of a raw-retaining schema-2 capture.

The original sensor-timed recording stays untouched. Output IVF has identical
packet bytes but consecutive 30 fps presentation timestamps as required by the
legacy scorer/replay tool. The source sensor IDs and ticks remain in metadata.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct

HEADER = struct.Struct('<4sHH4sHHIIII')
FRAME = struct.Struct('<IQ')
RAW_BYTES = 1920 * 1088 * 3 // 2


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def prepare(source_path, output, image, clip_id, split, *, allow_gaps=False):
    if allow_gaps and split != 'tuning':
        raise ValueError('gapped recordings are diagnostic only')
    source_path, output, image = Path(source_path).resolve(), Path(output), Path(image).resolve()
    data = json.loads(source_path.read_text())
    frames = data['frames']
    if data.get('schema_version') != 2 or not frames or not data.get('reference_path'):
        raise ValueError('capture must be schema 2 with retained raw I420 and frames')
    raw = (source_path.parent / data['reference_path']).resolve(strict=True)
    ivf = (source_path.parent / data['av1_path']).resolve(strict=True)
    if raw.stat().st_size != len(frames) * RAW_BYTES:
        raise ValueError('raw reference length differs from capture frame count')
    epoch = frames[0]['epoch']
    hz = frames[0]['capture_timestamp_hz']
    first_time = frames[0]['capture_timestamp']
    if not isinstance(hz, int) or hz <= 0:
        raise ValueError('invalid capture clock')
    previous = None
    missing = 0
    for i, entry in enumerate(frames):
        if (entry['epoch'] != epoch or entry['capture_timestamp_hz'] != hz or
            entry['reference_offset'] != i * RAW_BYTES or
            entry['pts'] != entry['capture_timestamp'] - first_time):
            raise ValueError(f'capture metadata inconsistent at frame {i}')
        if previous:
            gap = entry['frame_id'] - previous['frame_id'] - 1
            if (gap < 0 or (gap and not allow_gaps) or
                    entry['capture_timestamp'] <= previous['capture_timestamp']):
                raise ValueError(f'frame ID gap or non-increasing timestamp at frame {i}')
            missing += gap
        previous = entry
    output.mkdir(parents=True, exist_ok=False)
    try:
        os.link(raw, output / 'reference.i420')
    except OSError:
        (output / 'reference.i420').symlink_to(raw)
    manifest = dict(schema_version=1, clip_id=clip_id, split=split, qindex=80,
                    capture_mode='paired', pixel_format='yuv420p',
                    visible_width=1920, visible_height=1080, coded_width=1920, coded_height=1088,
                    fps=dict(numerator=30, denominator=1), color=dict(matrix='bt709', range='limited'),
                    reference_path='reference.i420', av1_path='camera-fpga-av1.ivf',
                    image_sha256=sha(image), reference_sha256=sha(raw),
                    source_manifest=str(source_path), source_manifest_sha256=sha(source_path),
                    source_ivf_sha256=sha(ivf), capture_clock='sensor',
                    capture_timestamp_hz=hz, sensor_epoch=epoch, frames=[])
    if allow_gaps:
        manifest.update(diagnostic_only=True, missing_sensor_frames=missing)
    with ivf.open('rb') as inp, (output / manifest['av1_path']).open('wb') as out:
        header = inp.read(HEADER.size)
        if len(header) != HEADER.size:
            raise ValueError('truncated IVF header')
        magic, ver, size, codec, width, height, rate, scale, count, reserved = HEADER.unpack(header)
        if ((magic, ver, size, codec, width, height, rate, scale, count, reserved) !=
                (b'DKIF', 0, 32, b'AV01', 1920, 1088, hz, 1, len(frames), 0)):
            raise ValueError('source IVF header differs from sensor-clock manifest')
        out.write(HEADER.pack(magic, ver, size, codec, width, height, 30, 1, count, 0))
        for i, row in enumerate(frames):
            header = inp.read(FRAME.size)
            if len(header) != FRAME.size:
                raise ValueError(f'truncated IVF frame header {i}')
            length, pts = FRAME.unpack(header)
            if not length or length != row['av1_packet_bytes'] or pts != row['pts']:
                raise ValueError(f'IVF packet metadata mismatch at {i}')
            packet = inp.read(length)
            if len(packet) != length:
                raise ValueError(f'truncated IVF packet {i}')
            out.write(FRAME.pack(length, i)); out.write(packet)
            manifest['frames'].append(dict(frame_id=i, reference_frame_id=i, av1_frame_id=i,
                pts=i, reference_offset=i*RAW_BYTES, av1_packet_bytes=length,
                completion_time_s=(row['capture_timestamp'] - first_time) / hz,
                sensor_frame_id=row['frame_id'], capture_timestamp=row['capture_timestamp']))
        if inp.read(1): raise ValueError('trailing IVF bytes')
    path = output / 'manifest.json'
    path.write_text(json.dumps(manifest, indent=2) + '\n')
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--clip-id', required=True)
    parser.add_argument('--split', choices=('tuning', 'acceptance'), default='acceptance')
    parser.add_argument('--allow-gaps', action='store_true',
                        help='measure retained pairs only, preserving sensor gaps for diagnostics')
    args = parser.parse_args()
    print(prepare(args.manifest, args.output, args.image, args.clip_id, args.split,
                  allow_gaps=args.allow_gaps))

if __name__ == '__main__': main()
