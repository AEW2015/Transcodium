"""Score ideal spatial reconstructions on the first N padded 1920x1088 I420 frames."""
import argparse
from hashlib import sha256
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import fmean
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'boards/scu200/source/camera/imx477/host'))
from score_fpga_av1 import MODEL, file_hash, find_vmaf

W, H = 1920, 1088
FRAME = W*H*3//2


def spatial(x, side, keep):
    """Integer rounded means or a separable orthonormal DCT-II projection."""
    h, w = x.shape
    cells = x.reshape(h//side, side, w//side, side)
    if keep == 1:
        n = side**2
        means = (cells.sum(axis=(1, 3), dtype=np.uint32) + n//2)//n
        return means.astype(np.uint8).repeat(side, 0).repeat(side, 1)
    rows = np.arange(keep)[:, None]
    basis = np.cos((np.arange(side)+0.5)*rows*(np.pi/side))*np.sqrt(2/side)
    basis[0] /= np.sqrt(2)
    projection = basis.T @ basis
    y = projection @ cells.swapaxes(1, 2) @ projection
    y = np.floor(y.swapaxes(1, 2).reshape(h, w)+0.5)
    return y.clip(0, 255).astype(np.uint8)


def write(path, frames, side=1, keep=1):
    with path.open('wb') as out:
        for frame in frames:
            for div, plane in zip((1, 2, 2), np.split(frame, (W*H, W*H*5//4))):
                x = plane.reshape(H//div, W//div)
                y = spatial(x, max(1, side//div), max(1, keep//div))
                out.write(y[:1080//div].tobytes())


def measure(folder, frames):
    reference, decoded, report = (folder/name for name in ('ref.i420', 'recon.i420', 'scores.json'))
    write(reference, frames)
    summary = dict(model=MODEL, frames=len(frames), visible_sha256=file_hash(reference), scores=[])
    for side, keep in [(16, 1), (8, 1), (4, 1), (2, 1), (16, 4), (16, 8), (16, 12), (16, 16)]:
        write(decoded, frames, side, keep)
        digest = file_hash(decoded)
        if keep == side and digest != summary['visible_sha256']:
            raise ValueError('Full basis must be the identity')
        subprocess.run([find_vmaf(), '-q', '-r', reference, '-d', decoded, '-w', '1920', '-h',
                        '1080', '-p', '420', '-b', '8', '--threads', '4', '--json', '--model',
                        f'version={MODEL}', '-o', report], check=True)
        output = json.loads(report.read_text())
        summary['vmaf_version'] = output['version']
        values = []
        for i, f in enumerate(output['frames']):
            score = float(f['metrics']['vmaf'])
            if f['frameNum'] != i or not isfinite(score) or not 0 <= score <= 100:
                raise ValueError(f'Bad VMAF at {i}')
            values.append(score)
        if len(values) != len(frames):
            raise ValueError('Incomplete VMAF report')
        summary['scores'].append(dict(luma_side=side, keep_square=keep, mean_vmaf=fmean(values),
                                      p05_vmaf=sorted(values)[ceil(.05*len(values))-1],
                                      decoded_visible_sha256=digest))
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--frames', type=int, default=12)
    args = parser.parse_args()
    if (args.frames < 1 or args.source.stat().st_size % FRAME
            or args.source.stat().st_size < args.frames*FRAME):
        parser.error('Need at least the requested number of complete padded I420 frames')
    data = np.memmap(args.source, mode='r', dtype=np.uint8, shape=(args.frames, FRAME))
    with TemporaryDirectory() as tmp:
        summary = measure(Path(tmp), data)
    summary['padded_sha256'] = sha256(data).hexdigest()
    print(json.dumps(summary, indent=2))
