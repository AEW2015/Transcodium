#!/usr/bin/env python3
"""Score a software reconstruction sweep on cached, checked RTL coefficients."""

import argparse
from fractions import Fraction
from hashlib import file_digest
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache', type=Path, help='Directory produced by test_av1_fdct_square.py --cache-dir')
    parser.add_argument('reference', type=Path, help='Corresponding visible, planar 1080p I420')
    parser.add_argument('--libaom', type=Path, required=True)
    parser.add_argument('--ffmpeg', required=True)
    parser.add_argument('--cxx', default='c++')
    parser.add_argument('--fps', type=Fraction, default=Fraction(30000, 1001))
    parser.add_argument('--keep', type=int, default=20)
    parser.add_argument('--qindices', type=int, nargs='+', default=(64, 96, 128, 160))
    args = parser.parse_args()
    reference = args.reference.resolve()
    frames, tail = divmod(reference.stat().st_size, 1920 * 1080 * 3 // 2)
    if not frames or tail or not 1 <= args.keep <= 32 or any(not 1 <= q <= 255 for q in args.qindices):
        parser.error('require complete 1080p frames, retained frequencies 1–32 and qindices 1–255')
    ffmpeg = shutil.which(args.ffmpeg)
    if not ffmpeg:
        parser.error('FFmpeg with libvmaf is required')
    ffmpeg = str(Path(ffmpeg).resolve())

    luma, chroma = (args.cache / name for name in ('32.i32', '16.i32'))
    if luma.stat().st_size != frames * 2040 * 1024 * 4 or chroma.stat().st_size != frames * 4080 * 256 * 4:
        parser.error('checked coefficient cache extent differs from reference')
    measure = run_path(str(HERE.parents[2] / 'tests/score_output_quality.py'))['measure']
    report = {'scope': 'Software quantization and inverse-DCT diagnostic of verified RTL forward coefficients',
              'encoded_bitstream': False, 'frames': frames, 'reference_sha256': digest(reference),
              'checked_rtl_coefficients_sha256': {'luma': digest(luma), 'chroma': digest(chroma)},
              'luma_keep': args.keep, 'chroma_keep': (args.keep + 1) // 2, 'cases': []}
    with TemporaryDirectory(prefix='hawkeye-av1-quant-sweep-') as temp:
        binary, reconstruction = Path(temp) / 'sweep', Path(temp) / 'reconstruction.i420'
        subprocess.run([args.cxx, '-std=c++17', '-O3', HERE / 'av1_fdct_sweep.cpp', args.libaom, '-lm', '-lpthread',
                        '-o', binary], check=True)
        for qindex in args.qindices:
            nz_y, nz_uv = map(int, subprocess.check_output(
                [binary, luma, chroma, reconstruction, str(frames), str(qindex), str(args.keep)], text=True).split())
            metrics = measure(ffmpeg, '1080p', args.fps, reconstruction, reference, None)
            coefficient_positions = frames * (2040 * 1024 + 4080 * 256)
            report['cases'].append({'qindex': qindex, 'nonzero_coefficients': {'Y': nz_y, 'UV': nz_uv},
                                    'nonzero_per_frame': (nz_y + nz_uv) / frames,
                                    'fraction_zero': 1 - (nz_y + nz_uv) / coefficient_positions,
                                    'vmaf': metrics['vmaf'], 'psnr_db': metrics['pooled_psnr_db_yuv'],
                                    'reconstruction_sha256': metrics['decoded_sha256']})
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
