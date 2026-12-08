#!/usr/bin/env python3
"""Measure closed-loop Blackmagic reconstruction and coefficient payload budget."""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
from shlex import join
import shutil
import subprocess
from tempfile import TemporaryDirectory

from trace_payload import HEIGHT, WIDTH, digest, measure_payload


HERE = Path(__file__).resolve().parent
AV1 = HERE.parents[1]
QUALITY = AV1 / 'quality'
ENTROPY = AV1 / 'entropy'
SCORER = AV1.parents[1] / 'tests/score_output_quality.py'
MODEL = 'av1_dc_entropy_block'
PROBE = QUALITY / 'av1_transform_reconstruct_tb.cpp'
LUMA_BYTES = WIDTH * HEIGHT
FRAME_BYTES = LUMA_BYTES * 3 // 2
PLANE_VARIANTS = ((32, 20), (16, 10))
SCOPE = {
    'scope': 'Closed-loop AV1 reconstruction and coefficient-only arithmetic payload on original Blackmagic P1 scaler output',
    'physical_hardware': False,
    'full_encoded_stream': False,
    'tile_capacity_bytes': 32768,
    'frame_egress_capacity_bytes': 65536,
    'reconstruction_mode': 'RTL DC prediction, transform, quantization and inverse with testbench-managed reconstructed borders',
    'rtl_entropy_mode': 'Actual accepted coefficient events checked against libaom syntax for every transform block',
    'payload_mode': 'Software libaom range-codes those events with tile-local contexts, including visible-unit DC sign weighting on the clipped 1080p bottom edge',
    'payload_exclusions': ['non-coefficient partition, mode and transform syntax', 'tile/frame/OBU framing', 'hardware egress'],
    'timing_scope': 'Serial per-plane simulation with testbench stalls and current RTL. No board throughput measurement.'}


def stage_reference(source, output, frames):
    source_digest = sha256()
    with source.open('rb') as nv12, output.open('wb') as i420:
        for _ in range(frames):
            frame = nv12.read(FRAME_BYTES)
            if len(frame) != FRAME_BYTES:
                raise ValueError('P1 scaler capture has fewer complete pictures than requested')
            source_digest.update(frame)
            i420.write(frame[:LUMA_BYTES])
            i420.write(frame[LUMA_BYTES::2])
            i420.write(frame[LUMA_BYTES + 1::2])
    return source_digest.hexdigest()


def build(args, work, snapshot, sources):
    flags = [args.cc, '-std=c99', '-O2', '-I', args.libaom_source, '-I', args.libaom_build]
    library = args.libaom_build / 'libaom.a'
    hook, oracle = work / 'av1_coeff_events_ref.o', work / 'av1_coeff_cdf_ref'
    subprocess.run([*flags, '-DAV1_REFERENCE_COEFF_EVENTS_NO_MAIN', '-c', snapshot / 'entropy/av1_coeff_events_ref.c',
                    '-o', hook], check=True)
    subprocess.run([*flags, snapshot / 'entropy/av1_coeff_cdf_ref.c', library, '-lm', '-pthread', '-o', oracle], check=True)
    executables = {}
    for size, _ in PLANE_VARIANTS:
        project = work / f'obj-{size}'
        command = [args.verilator, '--cc', '--exe', '--build', '-Wall', '-Wno-PINCONNECTEMPTY', '-j', '2',
                   '--top-module', MODEL, '--Mdir', project, f'-I{snapshot / "quality"}', f'-GSIZE={size}',
                   '-CFLAGS', f'-DFDCT_SIZE={size} -DDC_CLOSED_LOOP -DAV1_ENTROPY -DAV1_EVENT_CAPTURE',
                   '-LDFLAGS', join([str(hook), str(library), '-lm', '-pthread', '-Wl,--wrap=od_ec_encode_cdf_q15',
                                    '-Wl,--wrap=od_ec_encode_bool_q15']),
                   *(snapshot / source.relative_to(AV1) for source in sources if source.suffix == '.sv'),
                   snapshot / PROBE.relative_to(AV1)]
        log = args.output / f'build-{size}.log'
        with log.open('w') as output:
            status = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT)
        if status.returncode:
            raise SystemExit(f'{size}×{size} rate probe build failed. {log}\n' + '\n'.join(log.read_text().splitlines()[-20:]))
        executables[size] = project / f'V{MODEL}'
    return executables, oracle


def join_reconstruction(planes, output, frames):
    with planes[0].open('rb') as y, planes[1].open('rb') as uv, output.open('wb') as i420:
        for _ in range(frames):
            y_frame, uv_frame = y.read(LUMA_BYTES), uv.read(LUMA_BYTES // 2)
            if len(y_frame) != LUMA_BYTES or len(uv_frame) != LUMA_BYTES // 2:
                raise ValueError('incomplete reconstructed planes')
            i420.write(y_frame)
            i420.write(uv_frame)
        if y.read(1) or uv.read(1):
            raise ValueError('extra reconstructed plane data')


def run_qindex(args, qindex, tools, captures, work, reference, measure, ffmpeg):
    model, oracle = tools
    planes = []
    entropy_counts = {}
    for size, keep in PLANE_VARIANTS:
        plane = captures / f'q{qindex}-{size}.yuv'
        log = args.output / f'q{qindex}-{size}.log'
        command = [model[size], args.camera, plane, str(args.frames), str(qindex), str(keep), '0']
        with log.open('w') as output:
            subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, check=True)
        matches = re.search(r' entropy_blocks=(\d+) coefficient_events=(\d+) cycles=(\d+) max_block_cycles=(\d+)', log.read_text())
        keys = ('blocks', 'events', 'sequential_stall_model_cycles', 'max_block_cycles')
        if not matches:
            raise ValueError(f'AV1 {size}×{size} model did not report completed entropy replay')
        entropy_counts[str(size)] = dict(zip(keys, map(int, matches.groups()), strict=True))
        planes.append(plane)
    reconstruction = work / 'reconstructed.i420'
    join_reconstruction(planes, reconstruction, args.frames)
    measured = measure(ffmpeg, '1080p', Fraction(30000, 1001), reconstruction, reference, None)
    traces = [path.with_suffix('.yuv.events') for path in planes]
    payload = measure_payload(traces, qindex, args.frames, oracle, work)
    if not args.private_captures:
        for path in (*planes, *traces):
            path.unlink()
    return {'qindex': qindex, 'pictures': measured['frames'], 'reference_i420_sha256': measured['reference_sha256'],
            'reconstructed_i420_sha256': measured['decoded_sha256'], 'vmaf': measured['vmaf'],
            'psnr_yuv': measured['pooled_psnr_db_yuv'], 'scanned_coefficients_and_blocks': entropy_counts, **payload}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('camera', type=Path, help='Original Blackmagic P1 scaler RTL output in visible 1080p NV12')
    parser.add_argument('output', type=Path, help='New destination for path-free evidence and build/test logs')
    parser.add_argument('--libaom-source', type=Path, required=True, help='libaom 3.8.2 source tree')
    parser.add_argument('--libaom-build', type=Path, required=True, help='Matching build with libaom.a')
    parser.add_argument('--ffmpeg', required=True, help='FFmpeg with libvmaf enabled')
    parser.add_argument('--verilator', default='verilator')
    parser.add_argument('--cc', default='cc')
    parser.add_argument('--frames', type=int, default=6)
    parser.add_argument('--qindices', type=int, nargs='+', default=(120, 124))
    parser.add_argument('--private-captures', type=Path, help='Optional new folder for retained reconstruction and binary event traces')
    args = parser.parse_args()
    if not 1 <= args.frames <= 65535 or any(not 1 <= q <= 255 for q in args.qindices):
        parser.error('require 1–65535 complete frames and qindices 1–255')
    if len(set(args.qindices)) != len(args.qindices):
        parser.error('qindices must be distinct')
    if not (ffmpeg := shutil.which(args.ffmpeg)):
        parser.error('FFmpeg with libvmaf is required')
    args.output.mkdir()
    project_manifest = run_path(str(AV1 / 'scan/prepare_arria10_fit.py'))
    sources = tuple(AV1 / name for name in (*project_manifest['SCAN_SOURCES'], *project_manifest['ENTROPY_SOURCES']))
    proof = (*sources, PROBE, HERE / 'capture_trace.h', ENTROPY / 'av1_coeff_events_ref.c',
             ENTROPY / 'av1_coeff_events_ref.h', ENTROPY / 'av1_coeff_cdf_ref.c')
    report = {**SCOPE, 'luma_retained_frequencies': 20, 'chroma_retained_frequencies': 10,
              'libaom_archive_sha256': digest(args.libaom_build / 'libaom.a'),
              'payload_replay_sha256': digest(HERE / 'trace_payload.py'),
              'quality_tool_sha256': {'ffmpeg': digest(Path(ffmpeg)), 'scorer': digest(SCORER)},
              'results': []}
    measure = run_path(str(SCORER))['measure']
    with TemporaryDirectory(prefix='hawkeye-av1-closed-loop-rate-') as temp:
        work = Path(temp)
        snapshot = work / 'source'
        fingerprints = {}
        for path in proof:
            relative = path.relative_to(AV1)
            copy = snapshot / relative
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copy)
            fingerprints[str(relative)] = digest(copy)
        report['sources_sha256'] = fingerprints
        captures = args.private_captures or work
        if args.private_captures:
            captures.mkdir()
        reference = work / 'reference.i420'
        report['scaler_nv12_prefix_sha256'] = stage_reference(args.camera, reference, args.frames)
        tools = build(args, work, snapshot, sources)
        for qindex in args.qindices:
            result = run_qindex(args, qindex, tools, captures, work, reference, measure, ffmpeg)
            report['results'].append(result)
            print(json.dumps({key: result[key] for key in ('qindex', 'vmaf', 'maximum_tile_coefficient_bytes',
                                                          'maximum_frame_coefficient_bytes')}), flush=True)
            (args.output / 'closed-loop-budget-receipt.json').write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
