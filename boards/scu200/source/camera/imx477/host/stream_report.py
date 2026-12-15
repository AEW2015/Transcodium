"""Read sensor-timed cam6 recordings and check keyframe cadence."""
from pathlib import Path
from runpy import run_path
import json
import struct

ROOT = Path(__file__).resolve().parents[1]
STREAM = ROOT / 'ports/su45'
PACK = run_path(str(STREAM / 'host/pack.py'))


def inspect_stream(directory, *, adaptive=False):
    folder = Path(directory)
    summary = json.loads((folder / 'live.json').read_text())
    manifest = json.loads((folder / 'manifest.json').read_text())
    if summary['camera_format'] != 'cam6':
        raise ValueError('This recording did not use the on-chip AV1 encoder')
    keys, sizes = [], []
    previous_inter = 0
    frames = manifest['frames']
    with (folder / manifest['av1_path']).open('rb') as stream:
        if stream.read(4) != b'DKIF':
            raise ValueError('Missing IVF file header')
        stream.seek(32)
        for i, frame in enumerate(frames):
            count, timestamp = struct.unpack('<IQ', stream.read(12))
            if count != frame['av1_packet_bytes'] or timestamp != frame['pts']:
                raise ValueError(f'Packet size or sensor timestamp mismatch at pair {i+1}')
            packet = stream.read(count)
            key = packet.startswith(PACK['PREFIX'])
            prefix = PACK['PREFIX'] if key else PACK['INTER_PREFIX']
            payload = PACK['KEY'] if key else PACK['INTER']
            pos = len(prefix)
            while pos < len(packet) and packet[pos] & 128:
                pos += 1
            tile_size = count - pos - 1 - len(payload)
            expected = PACK['frame_header'](timestamp, tile_size, key=key)[12:]
            if len(packet) != count or not packet.startswith(expected):
                raise ValueError(f'Unexpected AV1 header at pair {i+1}')
            if key:
                keys.append(i)
            elif not keys or i-keys[-1] >= (120 if adaptive else 30) or previous_inter >= 32768:
                raise ValueError(f'Missing keyframe at pair {i+1}')
            previous_inter = 0 if key else tile_size
            sizes.append(count)
        if stream.read(1) or len(sizes) != summary['frames']:
            raise ValueError('Packet count differs from live score count')
    result = dict(frames=len(sizes), keyframes=len(keys), inter_frames=len(sizes)-len(keys),
                  key_indices=keys, native_bytes=sum(sizes), peak_packet=max(sizes),
                  mbps_at_30fps=sum(sizes)*240/len(sizes)/1e6)
    (folder/'stream.json').write_text(json.dumps(result, indent=2)+'\n')
    return result


def _compare_packets(camera, expected, count):
    """Compare the native AV1 packets, ignoring the IVF time base and PTS."""
    with camera.open('rb') as live, expected.open('rb') as model:
        live.seek(32)
        model.seek(32)
        for i in range(count):
            n, _ = struct.unpack('<IQ', live.read(12))
            m, _ = struct.unpack('<IQ', model.read(12))
            packet = live.read(n)
            if not n or n != m or len(packet) != n or packet != model.read(m):
                raise ValueError(f'FPGA and model packet differ at pair {i+1}')
        if live.read(1) or model.read(1):
            raise ValueError('Extra packets after final pair')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('recording', type=Path)
    parser.add_argument('--compare', type=Path, help='Compare native AV1 packets against an independent IVF')
    args = parser.parse_args()
    profile = json.loads((args.recording / 'profile.json').read_text())
    result = inspect_stream(args.recording, adaptive=profile['adaptive'])
    if args.compare:
        manifest = json.loads((args.recording / 'manifest.json').read_text())
        _compare_packets(args.recording / manifest['av1_path'], args.compare, result['frames'])
        result['matched_packets'] = result['frames']
    print(json.dumps(result, indent=2))
