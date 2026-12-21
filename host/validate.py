#!/usr/bin/env python3
"""Validate one mixed QPR8 result and reconstruct/decode its four AV1 pictures."""
import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import sys

RESULT_BYTES = 524288
TRAILER_MAGIC = 0x37525043
PROFILE = 0x37515642
GEOMETRY = ((1920, 1080), (1920, 1080), (1280, 720), (960, 540))
CAPS = (8, 6, 4, 2)
KEY = bytes.fromhex('120efe086f7fea00000020')


def bits(data):
    return ''.join(f'{v:08b}' for v in data)


def pack(bitstring):
    return int(bitstring.ljust((len(bitstring) + 7) // 8 * 8, '0'), 2).to_bytes((len(bitstring) + 7) // 8, 'big')


def leb(value):
    out = bytearray()
    while value >= 128:
        out.append(128 | (value & 127))
        value >>= 7
    out.append(value)
    return bytes(out)


def packet(tile, width, height, q):
    """Wrap the Z-S5 intra entropy tile in sequence and frame OBUs."""
    if (width, height) not in GEOMETRY or not tile or not 0 < q < 256:
        raise ValueError('invalid geometry, quantizer or empty tile')
    cw, ch = (width + 63) // 64 * 64, (height + 63) // 64 * 64
    seq = bits(bytes.fromhex('00000042abbfc3f0000020'))
    seq = pack(seq[:38] + f'{cw-1:011b}{ch-1:011b}' + seq[60:])
    dims = '1' * ((cw // 64 - 1).bit_length() + (ch // 64 - 1).bit_length())
    src = bits(KEY)
    hdr = pack(src[:7] + f'{width-1:016b}{height-1:016b}' + src[39:41] + dims + f'{q:08b}' + src[59:83])
    return b'\x12\0\x0a\x0b' + seq + b'\x32' + leb(len(hdr) + len(tile)) + hdr + tile


def parse(data, expected_id):
    if len(data) != RESULT_BYTES:
        raise ValueError(f'expected exactly {RESULT_BYTES} bytes')
    magic, length, reserved = struct.unpack_from('<IIQ', data, RESULT_BYTES - 16)
    if magic != TRAILER_MAGIC or reserved or not 64 <= length <= RESULT_BYTES - 16:
        raise ValueError('invalid trailer')
    if any(data[length:RESULT_BYTES - 16]):
        raise ValueError('nonzero envelope padding')
    body = length - 64
    if body % 136:
        raise ValueError('record alignment')
    fid, ticks, hz, flags, n0, n1, n2, n3, marker, footsize, zero, profile, *qs = struct.unpack_from('<QQIIIIII4sIQI4B', data, body)
    if fid != expected_id or hz != 250000000 or flags != 15 or marker != b'QPR8' or footsize != 64 or zero or profile != PROFILE:
        raise ValueError('footer or frame ID mismatch')
    if any(q not in (base, 160) for q, base in zip(qs, (96, 120, 112, 120))):
        raise ValueError(f'invalid lane quantizers {qs}')
    sizes = (n0, n1, n2, n3)
    if not all(sizes) or body // 136 != sum((n + 127) // 128 for n in sizes):
        raise ValueError('invalid lane lengths or record count')
    lanes = [bytearray() for _ in sizes]
    for pos in range(0, body, 136):
        tag, = struct.unpack_from('<Q', data, pos)
        if not 1 <= tag <= 4:
            raise ValueError('invalid lane tag')
        lanes[tag-1].extend(data[pos+8:pos+136])
    streams = []
    for buf, n, (width, height), q in zip(lanes, sizes, GEOMETRY, qs):
        if len(buf) != ((n + 127) // 128) * 128 or any(buf[n:]):
            raise ValueError('invalid tile padding or lane record count')
        streams.append(packet(bytes(buf[:n]), width, height, q))
    return fid, ticks, sizes, qs, streams


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('envelope', type=Path, help='one 524288-byte mixed QPR8 result')
    ap.add_argument('--frame-id', type=lambda v: int(v, 0), required=True, help='expected frame ID, decimal or 0x-prefixed')
    ap.add_argument('--ffmpeg', default='ffmpeg', help='FFmpeg executable with an AV1 decoder')
    ap.add_argument('--write-dir', type=Path, help='optionally save the reconstructed .av1 streams')
    args = ap.parse_args()
    fid, ticks, sizes, qs, streams = parse(args.envelope.read_bytes(), args.frame_id)
    if args.write_dir:
        args.write_dir.mkdir(parents=True, exist_ok=True)
    for cap, (width, height), size, q, stream in zip(CAPS, GEOMETRY, sizes, qs, streams):
        if args.write_dir:
            (args.write_dir / f'{cap}M.av1').write_bytes(stream)
        cmd = [args.ffmpeg, '-v', 'error', '-xerror', '-err_detect', 'explode', '-threads', '1', '-f', 'obu', '-i', 'pipe:0', '-frames:v', '2', '-vf', f'crop={width}:{height}:0:0', '-pix_fmt', 'yuv420p', '-f', 'rawvideo', 'pipe:1']
        result = subprocess.run(cmd, input=stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        expected = width * height * 3 // 2
        if result.returncode or len(result.stdout) != expected:
            raise ValueError(f'{cap}M decode failed or unexpected picture size {len(result.stdout)} (expected {expected}): {result.stderr.decode(errors="replace").strip()}')
        print(f'{cap}M {width}x{height} Q={q} tile={size} native_sha256={hashlib.sha256(stream).hexdigest()} decoded_sha256={hashlib.sha256(result.stdout).hexdigest()}')
    print(f'PASS frame_id=0x{fid:016x} ticks={ticks} four decoded pictures')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, struct.error) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        sys.exit(1)
