"""Offline sensitivity of one inter picture to AC suppression, with correct VMAF neighbors."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

CAMERA = Path(__file__).resolve().parents[1]
AV2 = CAMERA.parents[4]/'codecs/av2'
sys.path[:0] = [str(CAMERA/'host'), str(AV2/'model'), str(AV2/'verify')]
from ac_encoder import ACEncoder
from av2_benchmark import decoder, file_hash, find_vmaf, packets, require
from cam7 import RAW_BYTES, TILE_AC, VISIBLE_BYTES
from sequence import write_ivf


def part(path, start, count, size=VISIBLE_BYTES):
    with path.open('rb') as f:
        f.seek(start*size)
        data = f.read(count*size)
    require(len(data) == count*size, 'Short recording')
    return data


def test(src, tmp):
    info = json.loads((src/'quality.json').read_text())
    require(info['layout'] == TILE_AC, 'Expected AC layout')
    for file, tag in [('visible.i420', 'visible'), ('decoded.i420', 'decoded_visible'),
                      ('reference.i420', 'reference'), ('av2.ivf', 'ivf')]:
        require(file_hash(src/file) == info[tag+'_sha256'], f'Changed {file}')
    i, keys = info['worst_index'], info['key_indices']
    require(0 < i < info['frames']-1 and i not in keys, 'Need an interior inter picture')
    key = max(k for k in keys if k < i)
    pair = [part(src/'reference.i420', j, 1, RAW_BYTES) for j in (key, i)]
    window = part(src/'decoded.i420', i-1, 3)
    (tmp/'ref').write_bytes(part(src/'visible.i420', i-1, 3))
    old = json.loads((src/'scores.json').read_text())
    recorded = list(packets(src/'av2.ivf', 'AV02', info['frames']))
    results = []
    for threshold in (3, 2, 1):
        # No other inter frame updates the reference or the CDFs.
        # Retain the original order hint when comparing native packet bytes.
        enc = ACEncoder(ac_deadzone=threshold)
        first = enc.encode(pair[0])
        enc.index = i-key
        current = enc.encode(pair[1])
        if threshold == 3:
            require(current[2] == recorded[i], 'Failed to reproduce hardware packet')
        write_ivf(tmp/'stream.ivf', [first[2], current[2]])
        run = subprocess.run([decoder(), '--rawvideo', '-o', tmp/'pair', tmp/'stream.ivf'],
                             capture_output=True, check=True)
        require(b'warning' not in run.stderr.lower() and
                (tmp/'pair').read_bytes() == first[3]+current[3], 'Unexpected stock decode')
        # VMAF motion depends on neighboring source pictures. Scoring the
        # key immediately followed by this picture can change the metric.
        (tmp/'test').write_bytes(window[:VISIBLE_BYTES]+current[3]+window[2*VISIBLE_BYTES:])
        subprocess.run([find_vmaf(), '-q', '-w', '1920', '-h', '1080', '-p', '420', '-b', '8',
                        '-r', tmp/'ref', '-d', tmp/'test', '--json', '--model',
                        'version='+info['model'], '-o', tmp/'scores.json'], check=True)
        scores = json.loads((tmp/'scores.json').read_text())
        score = scores['frames'][1]['metrics']['vmaf']
        require(scores['version'] == old['version'], 'Scoring version changed')
        if threshold == 3:
            require(score == old['frames'][i]['metrics']['vmaf'], 'Wrong temporal context')
        results.append(dict(ac_deadzone=threshold, packet_bytes=len(current[2]), vmaf=score))
    return dict(frame=i, key=key, trials=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(dir=args.capture) as d:
        report = test(args.capture, Path(d))
    print(report)
    (args.capture/'transition.json').write_text(json.dumps(report, indent=2)+'\n')
