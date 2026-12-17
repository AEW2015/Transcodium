#!/usr/bin/env python3
"""Check the first Drone 2 AV1 key in each drone2_bench.py candidate window.

After anchor_pixels.sh, run from imx477 with the normal Python and FFmpeg tools:
python3 -B "$P/hw/tests/anchor_pixels.py" "$O/pixels" "$O/compare30" --inputs "$D/benchmark/inputs"

The CSV reports the bits needed for the full anchor, even if it exceeds the RAM.
The test uses padded luma and compares the predicted overflow with frame two.
"""
from argparse import ArgumentParser
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1])]
from drone_profiles import PROFILES, TUNED
from drone2_bench import DEFAULT_ROOT, RAW_BYTES, WINDOWS, inputs
from report import digest, load, require, save_table

WIDTH, HEIGHT = 1920, 1088
PROFILE = PROFILES[TUNED]


def stimulus(path, raw, decoded):
    # Form each intra DC predictor independently from libdav1d's neighboring
    # samples. Order samples within a row with the left pixel in bits 7:0.
    with path.open('w') as out:
        for y in range(0, HEIGHT, 16):
            for x in range(0, WIDTH, 16):
                p = y * WIDTH + x
                top = decoded[p-WIDTH:p-WIDTH+16] if y else b''
                left = decoded[p-1:p-1+16*WIDTH:WIDTH] if x else b''
                edges = top + left
                n = len(edges)
                dc = (sum(edges) + n//2)//n if n else 128
                out.write(f'{dc:032x}\n')
                for plane in raw, decoded:
                    for start in range(p, p+16*WIDTH, WIDTH):
                        out.write(plane[start:start+16][::-1].hex() + '\n')


def check(args, run, name, tmp):
    folder = args.comparison/'candidate'/name
    capture = load(folder/'capture.json')
    result = load(folder/'results.json')
    rows = capture['rows']['AV01']
    build = run['builds']['candidate']
    for record in capture, result:
        require(record['scene'] == name and record['count'] == run['frames']
                and record['variant'] == build['config'] == PROFILE
                and record['simulator_sha256'] == build['sim_sha256'],
                f'Unexpected candidate in {folder}')
    require(len(rows) == run['frames'] >= 2 and rows[0]['key']
            and [i for i, r in enumerate(rows) if r['key']] == result['AV01']['key_indices'],
            f'Invalid key schedule in {folder}')
    ivf = folder/'AV01.ivf'
    require(digest(ivf) == result['AV01']['ivf_sha256'], f'Changed stream in {folder}')
    source, _, _, hashes = inputs(args, name, tmp)
    require(hashes == [rows[0]['raw_sha256']], f'Wrong source frame in {folder}')
    with source.open('rb') as f:
        raw = f.read(RAW_BYTES)
    decoded = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '1', '-c:v', 'libdav1d',
        '-i', ivf, '-frames:v', '1', '-pix_fmt', 'yuv420p', '-f', 'rawvideo', '-'])
    require(len(decoded) == RAW_BYTES, f'Incorrect decoded frame size in {folder}')
    stimulus(tmp/'pixels.hex', raw, decoded)
    log = subprocess.check_output([args.build/'obj/Vanchor_pixels', '+FILE=pixels.hex'],
                                  cwd=tmp, text=True)
    line = next((s for s in log.splitlines() if s.startswith('ANCHOR_PIXELS_PASS ')), None)
    require(line, f'No pixel check result for {name}\n{log}')
    pixels, diag, bits = map(int, line.split()[1:])
    overflow = bits > PROFILE['av1_anchor_kib'] * 8192
    require(pixels == WIDTH * HEIGHT and overflow == rows[1]['key'],
            f'Incomplete pixel check or unexpected key decision for {name}')
    print(f'{name:20s} {pixels} pixels  {bits:7d} bits  next key {int(overflow)}', flush=True)
    return dict(window=name, pixels=pixels, diag7_nonzero=diag, bits=bits, KiB=round(bits/8192, 3),
                overflow=int(overflow), next_key=int(rows[1]['key']))


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path, help='Build directory from anchor_pixels.sh')
    p.add_argument('comparison', type=Path, help='Output directory from drone2_bench.py')
    p.add_argument('--source', type=Path, default=DEFAULT_ROOT/'source', help='Original clips')
    p.add_argument('--inputs', type=Path, help='Optional prepared, hash-checked inputs')
    p.set_defaults(frames=1)
    args = p.parse_args()
    args.build = args.build.resolve()
    subprocess.run(['sha256sum', '--quiet', '-c', 'pixels.sha256'], cwd=args.build, check=True)
    run = load(args.comparison/'run.json')
    names = run['windows']
    require(names and len(set(names)) == len(names) and set(names) <= WINDOWS.keys()
            and run['clips_sha256'] == digest(HERE.parents[1]/'clips.json'),
            'Wrong clip manifest or window list')
    rows = []
    for name in names:
        with TemporaryDirectory(dir=args.build) as tmp:
            rows.append(check(args, run, name, Path(tmp)))
    out = args.build/'anchor-occupancy.csv'
    save_table(out, rows)
    print('AV1_ANCHOR_PIXELS_PASS', sum(r['pixels'] for r in rows), 'luma pixels', out)


if __name__ == '__main__':
    main()
