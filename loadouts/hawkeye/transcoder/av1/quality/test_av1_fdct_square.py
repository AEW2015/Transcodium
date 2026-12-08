#!/usr/bin/env python3
"""Cross-check the standalone AV1 forward transforms against libaom C."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent


def probe(args, temp, flags):
    sources = [args.line_core, args.square_core]
    sources += [HERE / f'{module}.sv' for module in
                ('av1_fdct_square', 'av1_qcoeff_square', 'av1_transform_quantize', 'av1_idct_square',
                 'av1_transform_reconstruct')]
    model = 'av1_transform_reconstruct'
    extra_flags = ''
    if args.closed_loop:
        model = 'av1_dc_transform_reconstruct'
        sources += [HERE.parent / 'intra/av1_dc_predict_square.sv', HERE / f'{model}.sv']
        extra_flags = ' -DDC_CLOSED_LOOP'
    if args.scan or args.entropy:
        model = 'av1_dc_scanned_block'
        sources += [HERE.parent / 'scan' / f'{module}.sv' for module in ('av1_coeff_scan', model)]
        extra_flags += ' -DAV1_SCANNED'
    if args.entropy:
        model = 'av1_dc_entropy_block'
        entropy = HERE.parent / 'entropy'
        sources += [entropy / f'{module}.sv' for module in ('av1_coeff_events', model)]
        sources += [HERE.parent / 'scan' / f'{module}.sv' for module in ('av1_eob_symbols', 'av1_coeff_context')]
        extra_flags = ' -DDC_CLOSED_LOOP -DAV1_ENTROPY'
        oracle = temp / 'av1_coeff_events_ref.o'
        subprocess.run([args.cc, '-std=c99', '-O2', '-DAV1_REFERENCE_COEFF_EVENTS_NO_MAIN',
                        '-I', args.libaom_source, '-I', args.libaom.resolve().parent,
                        '-c', entropy / 'av1_coeff_events_ref.c', '-o', oracle], check=True)
        flags = (f'{shlex.quote(str(oracle))} {flags} -Wl,--wrap=od_ec_encode_cdf_q15 '
                 '-Wl,--wrap=od_ec_encode_bool_q15')
    variants = ((32, args.keep), (16, (args.keep + 1) // 2))
    lint_options = ['-Wno-PINCONNECTEMPTY'] if args.entropy else []
    binaries = {}
    for size, _ in variants:
        obj = temp / f'probe-{size}'
        command = [args.verilator, '--cc', '--exe', '--build', '-Wall', *lint_options, '-j', str(args.build_jobs), '--top-module', model,
                   '--Mdir', obj, f'-I{HERE}', f'-GSIZE={size}', '-CFLAGS', f'-DFDCT_SIZE={size}{extra_flags}', '-LDFLAGS', flags,
                   *sources, HERE / 'av1_transform_reconstruct_tb.cpp']
        subprocess.run(command, stdout=subprocess.DEVNULL, check=True)
        binaries[size] = obj / f'V{model}'

    partitions = min(args.probe_jobs, args.frames)
    spans = [(index * args.frames // partitions, (index + 1) * args.frames // partitions)
             for index in range(partitions)]
    jobs = []
    for first, end in spans:
        for size, keep in variants:
            output = temp / f'plane-{size}-{first}.yuv'
            jobs.append([binaries[size], args.camera, output, str(end - first), str(args.qindex), str(keep), str(first)])
    with ThreadPoolExecutor(max_workers=args.probe_jobs) as pool:
        results = [pool.submit(subprocess.run, command, check=True) for command in jobs]
        for result in results:
            result.result()

    luma_bytes = 1920 * 1080
    with args.probe_output.open('xb') as output:
        for first, end in spans:
            with (temp / f'plane-32-{first}.yuv').open('rb') as luma, (temp / f'plane-16-{first}.yuv').open('rb') as chroma:
                for _ in range(first, end):
                    y, uv = luma.read(luma_bytes), chroma.read(luma_bytes // 2)
                    if len(y) != luma_bytes or len(uv) != luma_bytes // 2:
                        raise ValueError('diagnostic reconstruction had a partial picture')
                    output.write(y + uv)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verilator', default='verilator')
    parser.add_argument('--line-core', type=Path, default=HERE / 'av1_dct_line.sv')
    parser.add_argument('--square-core', type=Path, default=HERE / 'av1_dct_square_core.sv')
    parser.add_argument('--build-jobs', type=int, default=3)
    parser.add_argument('--libaom', type=Path, required=True, help='libaom 3.8.2 static library with the C reference transforms')
    parser.add_argument('--camera', type=Path, help='Optional existing 1920×1080 NV12 capture from the FPGA scaler RTL')
    parser.add_argument('--frames', type=int, default=1)
    parser.add_argument('--cache-dir', type=Path, help='Save checked camera transform output for diagnostic sweeps')
    parser.add_argument('--probe-output', type=Path, help='Write diagnostic I420 from the joined RTL reconstruction path')
    parser.add_argument('--closed-loop', action='store_true', help='Use reconstructed tile-local borders and the RTL DC predictor in the probe')
    parser.add_argument('--scan', action='store_true', help='Also check the entropy-bound RTL coefficient stream against libaom')
    parser.add_argument('--entropy', action='store_true', help='Check coefficient events from the joined RTL against the actual libaom encoder')
    parser.add_argument('--libaom-source', type=Path, help='libaom 3.8.2 sources for the coefficient event oracle')
    parser.add_argument('--cc', default='cc')
    parser.add_argument('--probe-jobs', type=int, default=1, help='Parallel plane or nonoverlapping frame-range probe jobs')
    parser.add_argument('--qindex', type=int, default=24, help='Fixed qindex for the diagnostic reconstruction')
    parser.add_argument('--keep', type=int, default=24, help='Retained luma frequencies per axis in the diagnostic reconstruction')
    args = parser.parse_args()
    if args.frames < 1 or args.probe_jobs < 1 or args.build_jobs < 1:
        parser.error('--frames, --probe-jobs and --build-jobs must be positive')
    args.square_core = args.square_core.resolve(strict=True)
    args.line_core = args.line_core.resolve(strict=True)
    if args.probe_output and (not args.camera or not 1 <= args.qindex <= 255 or not 1 <= args.keep <= 32):
        parser.error('the reconstruction probe needs a camera capture, qindex 1–255 and retained frequencies 1–32')
    if args.closed_loop and not args.probe_output:
        parser.error('--closed-loop requires --probe-output')
    if args.scan and not args.closed_loop:
        parser.error('--scan requires --closed-loop')
    if args.entropy and (args.scan or not args.closed_loop or not args.libaom_source):
        parser.error('--entropy requires --closed-loop and --libaom-source, and includes the coefficient scan')
    if args.cache_dir:
        if not args.camera or args.probe_output:
            parser.error('coefficient caching requires a camera capture and is separate from --probe-output')
        args.cache_dir.mkdir()
    flags = f'{shlex.quote(str(args.libaom.resolve(strict=True)))} -lm -lpthread'
    with TemporaryDirectory(prefix='hawkeye-av1-fdct-') as temp:
        if args.probe_output:
            probe(args, Path(temp), flags)
            return
        for size in (32, 16):
            obj = Path(temp) / f'obj-{size}'
            command = [args.verilator, '--cc', '--exe', '--build', '-Wall', '-j', str(args.build_jobs), '--top-module', 'av1_fdct_square',
                       '--Mdir', obj, f'-I{HERE}', f'-GSIZE={size}', '-CFLAGS', f'-DFDCT_SIZE={size}', '-LDFLAGS', flags,
                       args.line_core, args.square_core, HERE / 'av1_fdct_square.sv',
                       HERE / 'av1_fdct_square_tb.cpp']
            subprocess.run(command, stdout=subprocess.DEVNULL, check=True)
            replay = [obj / 'Vav1_fdct_square']
            if args.camera:
                replay += [args.camera, str(args.frames)]
                if args.cache_dir:
                    replay.append(args.cache_dir / f'{size}.i32')
            subprocess.run(replay, check=True)
            inverse_obj = Path(temp) / f'obj-inverse-{size}'
            command = [args.verilator, '--cc', '--exe', '--build', '-Wall', '-j', str(args.build_jobs), '--top-module', 'av1_idct_square',
                       '--Mdir', inverse_obj, f'-I{HERE}', f'-GSIZE={size}', '-CFLAGS', f'-DFDCT_SIZE={size}', '-LDFLAGS', flags,
                       args.line_core, args.square_core, HERE / 'av1_idct_square.sv',
                       HERE / 'av1_idct_square_tb.cpp']
            subprocess.run(command, stdout=subprocess.DEVNULL, check=True)
            subprocess.run([inverse_obj / 'Vav1_idct_square'], check=True)
        for scale in (1, 0):
            obj = Path(temp) / f'obj-quant-{scale}'
            command = [args.verilator, '--cc', '--exe', '--build', '-Wall', '-j', str(args.build_jobs), '--top-module', 'av1_qcoeff_square',
                       '--Mdir', obj, f'-I{HERE}', f"-GTX32=1'b{scale}", '-CFLAGS', f'-DQUANT_SCALE={scale}',
                       '-LDFLAGS', flags, HERE / 'av1_qcoeff_square.sv', HERE / 'av1_qcoeff_square_tb.cpp']
            subprocess.run(command, stdout=subprocess.DEVNULL, check=True)
            subprocess.run([obj / 'Vav1_qcoeff_square'], check=True)


if __name__ == '__main__':
    main()
