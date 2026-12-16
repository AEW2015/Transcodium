"""Verify each recorded cam7 or cam8 AV2 packet and decoded sample against the encoder model."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

CAMERA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CAMERA/'host'))
sys.path.insert(0, str(CAMERA.parents[4]/'codecs/av2/model'))
from av2_benchmark import COLOR, capture_layout, decoder, file_hash, packets, require, timing
from av2_packet import QINDEX
from cam7 import RAW_BYTES, TICKS, TILE_AC, TILE_DC, VISIBLE_BYTES
from cam8 import BURST_PROFILES, DETAIL_PROFILES, MOTION_PROFILES, PROFILE_ADAPTIVE, recorded_profile
from encoder import Encoder


def match(want, got, label, *, pixels=False):
    if want == got:
        return
    j = next((i for i, (a,b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
    if pixels:
        plane, pos, width = ('Y', j, 1920) if j < 2073600 else (
            ('U', j-2073600, 960) if j < 2592000 else ('V', j-2592000, 960))
        where = f'plane {plane} x={pos%width} y={pos//width}'
    else:
        where = f'native packet byte {j}'
    raise ValueError(f'{label}, {where}, model={want[j:j+8].hex()} actual={got[j:j+8].hex()} '
                     f'lengths={len(want)}/{len(got)}')


def verify(folder):
    folder = Path(folder)
    raw, ivf = folder/'reference.i420', folder/'av2.ivf'
    manifest = json.loads((folder/'capture.json').read_text())
    require(manifest['clock_hz'] == TICKS and manifest['color'] == COLOR, 'Unexpected clock or color')
    dual = manifest['format'] == 'CPR8'
    profile = recorded_profile(manifest) if dual else None
    if dual:
        require(manifest['source'] == 'J31 cam8 FPGA',
                'Expected the physical dual-encoder profile')
        ivf = folder/'AV02.ivf'
        rows = manifest['rows']['AV02']
        layout = TILE_AC
    else:
        require(manifest['format'] == 'CPR7', 'Expected a CPR7 or CPR8 recording')
        rows = manifest['frames']
        layout = capture_layout(manifest)
    count = len(rows)
    result = timing(rows)
    require(raw.stat().st_size == count*RAW_BYTES, 'Incomplete raw capture')
    avm = decoder()
    if layout == TILE_AC:
        from ac_encoder import ACEncoder
        options = dict(motion=profile in MOTION_PROFILES, burst=profile in BURST_PROFILES)
        if profile in DETAIL_PROFILES:
            options['detail'] = True
        if profile == PROFILE_ADAPTIVE:
            options['adaptive'] = True
        model = ACEncoder(**options)
    else:
        model = Encoder(deadzone=2)
    keys = []
    native_bytes = 0
    with TemporaryDirectory(dir=folder) as tmp:
        decoded = Path(tmp)/'stock.i420'
        run = subprocess.run([avm, '--i420', '--output-bit-depth=8', '-o', decoded, ivf],
                             capture_output=True, check=True)
        require(b'warning' not in run.stderr.lower(), run.stderr.decode(errors='replace'))
        require(decoded.stat().st_size == count*VISIBLE_BYTES, 'Incorrect AVM visible frame count')
        with raw.open('rb') as src, decoded.open('rb') as rec:
            for i, actual in enumerate(packets(ivf, 'AV02', count)):
                row = rows[i]
                label = f"frame {i}, sensor ID {row['sensor_id']}"
                picture = src.read(RAW_BYTES)
                require(sha256(picture).hexdigest() == row['raw_sha256'], f'{label}, raw hash differs')
                require(sha256(actual).hexdigest() == row['packet_sha256'] and
                        len(actual) == row['packet_bytes'], f'{label}, packet hash or size differs')
                if not dual:
                    require(row['qindex'] == QINDEX, f'{label}, unexpected qindex')
                index, _, expected, recon = model.encode(picture)
                require(row['key'] == (index == 0), f'{label}, key flag differs')
                if index == 0:
                    keys.append(i)
                match(expected, actual, label)
                match(recon, rec.read(VISIBLE_BYTES), label, pixels=True)
                native_bytes += len(actual)
        digest = file_hash(decoded)
    result.update(layout=layout, frames=count, stock_matching_frames=count, model_matching_packets=count,
                  key_indices=keys, reference_sha256=file_hash(raw), ivf_sha256=file_hash(ivf),
                  decoded_visible_sha256=digest, decoder_sha256=file_hash(avm), native_bytes=native_bytes,
                  supplied_image_sha256=manifest['supplied_image_sha256'])
    if dual:
        data = json.loads((folder/'results.json').read_text())
        require(data['profile'] == profile, 'Quality pass differs in CPR8 profile')
        require(all(data[k] == manifest[k] for k in ('source','format','clock_hz','scene','count','color'))
                and data['count'] == count, 'Quality pass used a different capture')
        result['profile'] = profile
        scores = data['AV02']
        require(scores['timing'] == timing(rows), 'Quality pass differs in AV2 timing')
        for key in ('frames', 'key_indices', 'native_bytes', 'reference_sha256', 'ivf_sha256',
                    'decoded_visible_sha256', 'decoder_sha256'):
            require(result[key] == scores[key], f'Quality pass differs in {key}')
        require(result['supplied_image_sha256'] == data['supplied_image_sha256'], 'Different PDI')
    elif (folder/'quality.json').is_file():
        scores = json.loads((folder/'quality.json').read_text())
        require(scores.get('layout', TILE_DC) == layout, 'Quality pass differs in layout')
        for key in ('frames', 'key_indices', 'native_bytes', 'reference_sha256', 'ivf_sha256',
                    'decoded_visible_sha256', 'decoder_sha256', 'supplied_image_sha256'):
            require(result[key] == scores[key], f'Quality pass differs in {key}')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    args = parser.parse_args()
    result = verify(args.capture)
    report = json.dumps(result, indent=2)+'\n'
    (args.capture/'verified.json').write_text(report)
    print(report, end='')
