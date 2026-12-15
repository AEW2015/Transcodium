"""Offline replay of exact adaptive cam6 inputs with the restricted AV2 model."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

CAMERA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CAMERA/'host'))
sys.path.insert(0, str(CAMERA.parents[4]/'codecs/av2/verify'))
from av2_benchmark import adaptive, compare, estimate_at_rate, measure, require
from cam7 import FILE, FRAME, RAW_BYTES, VISIBLE_BYTES
from sequence import Encoder, write_ivf
from stream_report import PACK


def extract(parts, out, scene):
    """Preserve every native AV1 byte and start each segment at an archived key."""
    archives, keys, units = [], [], []
    with (out/'reference.i420').open('xb') as raw:
        for name, offset, count in parts:
            folder, start, count = Path(name), int(offset), int(count)
            info = adaptive(folder, scene)
            archives.append(dict(recording=folder.name, summary=info, start=start, count=count))
            manifest = json.loads((folder/'manifest.json').read_text())
            require(0 <= start and count >= 1 and start+count <= info['frames'],
                    'Requested range exceeds the capture')
            with (folder/manifest['reference_path']).open('rb') as inp:
                inp.seek(RAW_BYTES*start)
                for _ in range(count):
                    raw.write(inp.read(RAW_BYTES))
            with (folder/manifest['av1_path']).open('rb') as stream:
                stream.seek(FILE.size)
                for i, f in enumerate(manifest['frames'][:start+count]):
                    size, pts = FRAME.unpack(stream.read(FRAME.size))
                    require((size, pts) == (f['av1_packet_bytes'], f['pts']), f'Bad source packet {i}')
                    unit = stream.read(size)
                    if i >= start:
                        if unit.startswith(PACK['PREFIX']):
                            keys.append(len(units))
                        else:
                            require(i > start and unit.startswith(PACK['INTER_PREFIX']),
                                    f'Invalid AV1 packet {i} or segment starts without a key')
                        units.append(unit)
    with (out/'AV01.ivf').open('xb') as dst:
        dst.write(FILE.pack(b'DKIF', 0, 32, b'AV01', 1920, 1088, 30, 1, len(units), 0))
        for i, unit in enumerate(units):
            dst.write(FRAME.pack(len(unit), i))
            dst.write(unit)
    return archives, keys, len(units)


def model(out, count, deadzone, scene):
    folder = out/f'd{deadzone}'
    folder.mkdir()
    encoder = Encoder(deadzone)
    keys, packets, digests = [], [], []
    ref = out/'reference.i420'
    with ref.open('rb') as src:
        for i in range(count):
            index, tile, native, recon = encoder.encode(src.read(RAW_BYTES))
            if not index:
                keys.append(i)
            (folder/f'{i:04d}.tile').write_bytes(tile)
            packets.append(native)
            digests.append(sha256(recon).digest())
    write_ivf(folder/'stream.ivf', packets)
    result = measure(folder, ref, folder/'stream.ivf', 'AV02', count, scene=scene,
                     source='AV2 model', keys=keys)
    with (folder/'decoded.i420').open('rb') as decoded:
        for i, digest in enumerate(digests):
            require(sha256(decoded.read(VISIBLE_BYTES)).digest() == digest,
                    f'Reconstruction disagreement at frame {i}. Run codecs/av2/verify/sequence.py for the first sample')
    result.update(deadzone=deadzone, stock_matching_frames=count)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--scene', required=True)
    parser.add_argument('--clip', action='append', nargs=3, required=True, metavar=('CAM6', 'START', 'COUNT'),
                        help='Start at a key. Repeat to concatenate captures for a forced scene change.')
    parser.add_argument('--deadzone', type=int, nargs='+', default=[0, 2, 4])
    args = parser.parse_args()
    out = args.output
    out.mkdir(parents=True)
    archives, keys, count = extract(args.clip, out, args.scene)
    (out/'AV01').mkdir()
    av1 = measure(out/'AV01', out/'reference.i420', out/'AV01.ivf', 'AV01', count, scene=args.scene,
                  source='archived adaptive cam6 FPGA bytes', keys=keys)
    results = dict(archives=archives, av1=av1, points=[])
    for deadzone in args.deadzone:
        av2 = model(out, count, deadzone, args.scene)
        results['points'].append(dict(av2=av2, comparison=compare(av1, av2)))
    results['av2_vmaf_at_av1_rate_estimate'] = estimate_at_rate(
        av1, [point['av2'] for point in results['points']])
    (out/'results.json').write_text(json.dumps(results, indent=2)+'\n')
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
