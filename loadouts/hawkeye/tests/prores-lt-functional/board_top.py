#!/usr/bin/env python3
"""Run the six-picture native ProRes LT board-top replay with modeled endpoints."""

import argparse
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
QUARTUS = HERE.parents[1] / 'quartus'
COMMON = HERE.parent / 'hevc-native-replay'
P1_BENCH = HERE.parent / 'p1-native-replay/rtl/board_tb.sv'
P4_BENCH = HERE / 'p4_board_tb.sv'
HELPER = run_path(str(COMMON / 'replay.py'))
checked, require = HELPER['checked'], HELPER['require']
EXTENSIONS = {'p1': 'obu', 'p4': 'hevc'}
PERIOD_NS = 31_250_000


def stage(receipt, route, packets, oracle, output):
    proof = route['proof']
    repeat = proof['frames'] // proof['distinct_source_pictures']
    fixture = output / 'fixture'
    fixture.mkdir(parents=True)
    header = []
    for field, suffix, root, rows in (
        ('input', 'prores', packets, receipt['source_packets']),
        ('output', EXTENSIONS[proof['route']], oracle, route['encoded_oracles']['frames']),
    ):
        for index, row in enumerate(rows * repeat):
            name = f'frame-{index % len(rows)}.{suffix}'
            path = checked(root / name, row['sha256'])
            require(path.stat().st_size == row['bytes'], f'fixture extent differs for {path}')
            (fixture / f'frame-{index}.{suffix}').symlink_to(path)
        sizes = ', '.join(str(row['bytes']) for row in rows * repeat)
        header.append(f"localparam int {field}_bytes [{proof['frames']}] = '{{{sizes}}};")
    return fixture, '\n'.join(header) + '\n'


def expand_p4_testbench(source, input_stride, output_stride):
    """Expand the historical fixed twelve-picture paced bench for the distinct camera run."""
    changes = (
        ('INPUT_STRIDE = 3150000, ORACLE_STRIDE = 3150000',
         f'INPUT_STRIDE = {input_stride}, ORACLE_STRIDE = {output_stride}', 1),
        ('fixture_inputs [12*INPUT_STRIDE]', 'fixture_inputs [60*INPUT_STRIDE]', 1),
        ('fixture_outputs [12*OUTPUT_STRIDE]', 'fixture_outputs [60*ORACLE_STRIDE]', 1),
        ('dma_c2h_slot_beats [12]', 'dma_c2h_slot_beats [60]', 1),
        ('download_sequence >= 12', 'download_sequence >= 60', 1),
        ('upload_started[12], uploaded_at[12], submitted_at[12]', 'upload_started[60], uploaded_at[60], submitted_at[60]', 1),
        ('fenced_at[12], fetched_at[12]', 'fenced_at[60], fetched_at[60]', 1),
        ('retired < 12', 'retired < 60', 1),
        ('retired == 12', 'retired == 60', 1),
        ('next_input < 12', 'next_input < 60', 1),
        ('completed_uploads != 12 || completed_downloads != 12',
         'completed_uploads != 60 || completed_downloads != 60', 2),
        ('seq<12', 'seq<60', 3),
        ('frames=12', 'frames=60', 2),
    )
    for anchor, replacement, count in changes:
        require(source.count(anchor) == count, f'expected {count} P4 testbench occurrences of {anchor}')
        source = source.replace(anchor, replacement)
    return source


def run(args, receipt, route, *, model_sources=None, check_capture=None):
    p1 = args.route == 'p1'
    proof = route['proof']
    output, project = args.output.resolve(), args.project.resolve()
    profile = SimpleNamespace(recipe=route['recipe'], recipe_sha256=route['manifest_sha256'],
                              base_id=proof['base_id'], persona=1 if p1 else 4)
    sources = model_sources
    if sources is None:
        sources = list(HELPER['project_arguments'](project, QUARTUS / profile.recipe, profile))
    testbench = checked(P1_BENCH if p1 else P4_BENCH, route['source_testbench_sha256'])
    fixture, header = stage(receipt, route, args.packets.resolve(), args.oracle.resolve(), output)
    (output / ('fixed_hevc_fixture.svh' if p1 else 'fixed_avc_fixture.svh')).write_text(header)
    if p1:
        source = testbench.read_text()
        require(source.count('COUNT = 24,') == 1, 'P1 fixture-count declaration differs')
        testbench = output / 'board_tb.sv'
        testbench.write_text(source.replace('COUNT = 24,', f"COUNT = {proof['frames']},"))
    elif proof['frames'] == 60:
        input_stride = max(row['bytes'] for row in receipt['source_packets'])
        output_stride = max(row['bytes'] for row in route['encoded_oracles']['frames'])
        source = expand_p4_testbench(testbench.read_text(), input_stride, output_stride)
        testbench = output / 'board_tb.sv'
        testbench.write_text(source)
    checked(testbench, proof['model_testbench_sha256'])
    memory = COMMON / 'rtl/memory.sv' if p1 else HERE.parent / 'p3-native-replay/rtl/bank_a_model.sv'
    tool = HELPER['resolve_tool'](args.verilator)
    require(args.jobs >= 1, '--jobs must be positive')
    obj = output / 'obj'
    mode = ['--lint-only'] if args.lint else ['--binary', '-j', str(args.jobs), '--Mdir', obj, '-CFLAGS', '-O2']
    command = [tool, *mode, '--timing', '--assert', '-Wno-fatal', '--top-module', 'hawkeye_pio_replay_tb',
               f'-I{output}', *sources, COMMON / 'rtl/ip_model.sv', memory, COMMON / 'rtl/arria10_pr_avmm_bfm.sv', testbench]
    HELPER['run_logged'](command, project, output / 'build.log', HELPER['verilator_environment'](tool))
    if not args.lint:
        capture, trace = output / f'capture.{EXTENSIONS[args.route]}', output / 'replay.log'
        pacing = ['+pace-ns=31250000', '+timeout-ns=420000000'] if p1 else ['+paced32', '+timeout-ns=650000000']
        if not p1 and proof['frames'] == 60:
            pacing[-1] = '+timeout-ns=2025000000'
        HELPER['run_logged']([obj / 'Vhawkeye_pio_replay_tb', f'+fixture={fixture}', f'+capture={capture}', *pacing],
                             project, trace)
        if check_capture is None:
            score(args.route, proof, trace, capture, args.ffmpeg, args.dec265)
        else:
            proof = check_capture(proof, trace, capture, args.ffmpeg, args.dec265)
        (output / 'result.json').write_text(json.dumps(proof, indent=2) + '\n')


def score(route, proof, trace, capture, ffmpeg, dec265):
    checked(capture, proof['capture_sha256'])
    log = trace.read_text()
    if route == 'p1':
        origin, = re.findall(r'^PRORES_DUPLEX_RELEASE_START ns=(\d+)$', log, re.M)
        completions = re.findall(r'^PRORES_DUPLEX_NATIVE_EXACT sequence=\d+ bytes=\d+ ns=(\d+)$', log, re.M)
        points = [[int(origin) + i * PERIOD_NS, int(stamp)] for i, stamp in enumerate(completions)]
        marker = f"HAWKEYE_PRORES_NATIVE_DUPLEX_EXACT frames={proof['frames']} "
    else:
        points = [list(map(int, row)) for row in re.findall(
            r'^PCM_NATIVE_PACED .*?scheduled_release_ns=(\d+) .*?host_complete_ns=(\d+)$', log, re.M)]
        marker = f"PCM_NATIVE_PACED_PASS frames={proof['frames']} "
    require(marker in log and points == proof['release_and_completion_times_ns'], 'native replay timing differs')
    check_decoders(capture, EXTENSIONS[route], proof['stock_decoder_i420_sha256'], ffmpeg, dec265)


def check_decoders(capture, ext, decoders, ffmpeg, dec265):
    for decoder, pin in decoders.items():
        if decoder == 'libde265':
            with TemporaryDirectory(prefix='hawkeye-lt-decode-') as work:
                raw = Path(work) / 'decoded.i420'
                subprocess.run([dec265, '-q', '-t', '1', '-o', raw, capture], check=True, capture_output=True)
                checked(raw, pin)
        else:
            codec = 'hevc' if decoder == 'ffmpeg' else decoder
            command = [ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-f', ext, '-c:v', codec, '-i', capture,
                       '-pix_fmt', 'yuv420p', '-c:v', 'rawvideo', '-f', 'hash', '-']
            require(subprocess.check_output(command, text=True).strip() == 'SHA256=' + pin, f'{decoder} output differs')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('route', choices=EXTENSIONS)
    parser.add_argument('--ffmpeg', default='ffmpeg')
    parser.add_argument('--dec265', default='dec265')
    sub = parser.add_subparsers(dest='action', required=True)
    replay = sub.add_parser('run')
    for name in ('project', 'packets', 'oracle', 'output'):
        replay.add_argument(name, type=Path)
    replay.add_argument('--verilator', default='verilator')
    replay.add_argument('--jobs', type=int, default=1)
    replay.add_argument('--lint', action='store_true')
    assess = sub.add_parser('score')
    assess.add_argument('trace', type=Path)
    assess.add_argument('capture', type=Path)
    args = parser.parse_args()
    receipt = json.loads((HERE / 'board.json').read_text())
    route = receipt['routes'][args.route]
    try:
        if args.action == 'run':
            run(args, receipt, route)
            print(args.output / ('build.log' if args.lint else 'result.json'))
        else:
            score(args.route, route['proof'], args.trace, args.capture, args.ffmpeg, args.dec265)
            print(json.dumps(route['proof'], indent=2))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
