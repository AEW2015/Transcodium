#!/usr/bin/env python3
"""Run the six-picture native ProRes LT board-top replay with modeled endpoints."""

import argparse
from hashlib import sha256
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


def full_camera_scaler():
    return json.loads((HERE / 'blackmagic-all-135-scaler.json').read_text())


def checked_planar_frames(nv12, frame_count, fixture=None):
    luma_bytes = 1920 * 1080
    frame_bytes = luma_bytes * 3 // 2
    require(nv12.stat().st_size == frame_count * frame_bytes, 'full-clip NV12 extent differs')
    with nv12.open('rb') as src:
        for index in range(frame_count):
            frame = src.read(frame_bytes)
            require(len(frame) == frame_bytes, f'truncated NV12 picture {index}')
            if fixture is not None:
                require(sha256(frame).hexdigest() == fixture[index]['scaled_reference_sha256'],
                        f'full-clip scaler picture {index} differs')
            chroma = frame[luma_bytes:]
            yield frame[:luma_bytes] + chroma[::2] + chroma[1::2]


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
    if proof.get('source_timestamps') is not None and proof['route'] == 'p4':
        for column, field in enumerate(('pts', 'dts')):
            values = ', '.join(f"64'sd{row[column]}" for row in proof['source_timestamps'])
            header.append(f"localparam logic signed [63:0] source_{field} [{proof['frames']}] = '{{{values}}};")
    return fixture, '\n'.join(header) + '\n'


def expand_p4_testbench(source, input_stride, output_stride, frames=60, *, full_clip=False):
    """Expand the historical fixed twelve-picture paced bench for a distinct camera run."""
    changes = (
        ('INPUT_STRIDE = 3150000, ORACLE_STRIDE = 3150000',
         f'INPUT_STRIDE = {input_stride}, ORACLE_STRIDE = {output_stride}', 1),
        ('fixture_inputs [12*INPUT_STRIDE]', f'fixture_inputs [{frames}*INPUT_STRIDE]', 1),
        ('fixture_outputs [12*OUTPUT_STRIDE]', f'fixture_outputs [{frames}*ORACLE_STRIDE]', 1),
        ('dma_c2h_slot_beats [12]', f'dma_c2h_slot_beats [{frames}]', 1),
        ('download_sequence >= 12', f'download_sequence >= {frames}', 1),
        ('upload_started[12], uploaded_at[12], submitted_at[12]',
         f'upload_started[{frames}], uploaded_at[{frames}], submitted_at[{frames}]', 1),
        ('fenced_at[12], fetched_at[12]', f'fenced_at[{frames}], fetched_at[{frames}]', 1),
        ('retired < 12', f'retired < {frames}', 1),
        ('retired == 12', f'retired == {frames}', 1),
        ('next_input < 12', f'next_input < {frames}', 1),
        ('completed_uploads != 12 || completed_downloads != 12',
         f'completed_uploads != {frames} || completed_downloads != {frames}', 2),
        ('seq<12', f'seq<{frames}', 3),
        ('frames=12', f'frames={frames}', 2),
    )
    if full_clip:
        changes += (('int limit_ns = 475000000;', 'longint unsigned limit_ns = 475000000;', 1),)
        changes += tuple((old, new, 1) for field in ('pts', 'dts') for old, new in (
            (f"row.{field} = 64'(seq)", f'row.{field} = source_{field}[seq]'),
            (f"result.{field} != 64'(seq)", f'result.{field} != source_{field}[seq]'),
        ))
        fence = '        $display("AVC_DUPLEX_FENCED sequence=%0d bytes=%0d ns=%0t",'
        changes += ((fence, '        $display("PCM_NATIVE_CAMERA_TAG sequence=%0d pts=%0d dts=%0d",\n'
                            '                 seq, $signed(result.pts), $signed(result.dts));\n' + fence, 1),)
        # The full clip exceeds Verilator's capacity for a single unpacked byte array.
        # Each simulated host DMA direction has one outstanding packet, so the host
        # model can load its source or expected bytes just before starting that DMA.
        changes += (
            ('int capture_fd;', 'int capture_fd;\n    string fixture_dir;', 1),
            ('string fixture_dir, out;', 'string out;', 1),
            ('int fd, loaded, reads_before, posts_before;', 'int reads_before, posts_before;', 1),
            (f'fixture_inputs [{frames}*INPUT_STRIDE]', 'fixture_inputs [INPUT_STRIDE]', 1),
            (f'fixture_outputs [{frames}*ORACLE_STRIDE]', 'fixture_outputs [ORACLE_STRIDE]', 1),
            ('fixture_index(download_sequence)*ORACLE_STRIDE+download_next', 'download_next', 2),
            ('fixture_index(local_seq)*INPUT_STRIDE+', '', 2),
            ('        upload_sequence = seq;', '''        int fd, loaded;
        fd = $fopen($sformatf("%s/frame-%0d.prores", fixture_dir, seq), "rb");
        if (fd == 0) $fatal(1, "failed to open source ProRes picture %0d", seq);
        loaded = $fread(fixture_inputs, fd, 0, input_bytes[seq]);
        $fclose(fd);
        if (loaded != input_bytes[seq]) $fatal(1, "wrong source ProRes length for picture %0d", seq);
        upload_sequence = seq;''', 1),
            ('        download_sequence = seq;', '''        int fd, loaded;
        fd = $fopen($sformatf("%s/frame-%0d.hevc", fixture_dir, seq), "rb");
        if (fd == 0) $fatal(1, "failed to open HEVC oracle picture %0d", seq);
        loaded = $fread(fixture_outputs, fd, 0, output_bytes[seq]);
        $fclose(fd);
        if (loaded != output_bytes[seq]) $fatal(1, "wrong HEVC oracle length for picture %0d", seq);
        download_sequence = seq;''', 1),
        )
    for anchor, replacement, count in changes:
        require(source.count(anchor) == count, f'expected {count} P4 testbench occurrences of {anchor}')
        source = source.replace(anchor, replacement)
    if full_clip:
        source, count = re.subn(r'        for \(int seq=0; seq<\d+; seq\+\+\) begin\n'
                                r'            fd = \$fopen\(.*?\n        end\n(?=        repeat \(8\))',
                                '', source, flags=re.S)
        require(count == 1, 'expected one P4 fixture preload')
    return source


def p4_testbench_source(source, receipt, route):
    proof = route['proof']
    if proof['frames'] != 12:
        input_stride = max(row['bytes'] for row in receipt['source_packets'])
        output_stride = max(row['bytes'] for row in route['encoded_oracles']['frames'])
        source = expand_p4_testbench(source, input_stride, output_stride, proof['frames'],
                                    full_clip='source_timestamps' in proof)
    burst_beats = proof.get('result_read_burst_beats', 8)
    if burst_beats != 8:
        require(burst_beats == 16, 'unsupported P4 result-read burst width')
        changes = (
            ('beats > 8 ||', 'beats > 16 ||\n            int\'(expected_address[11:0]) + beats * 32 > 4096 ||', 1),
            ('beats == 8) dma_c2h_eight++', 'beats == 16) dma_c2h_eight++', 1),
            ('c2h_eight', 'c2h_full', 4),
        )
        for old, new, count in changes:
            require(source.count(old) == count, f'expected {count} P4 width-check occurrences of {old}')
            source = source.replace(old, new)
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
    elif proof['frames'] != 12 or proof.get('result_read_burst_beats', 8) != 8:
        source = p4_testbench_source(testbench.read_text(), receipt, route)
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
        if not p1 and proof['frames'] != 12:
            pacing[-1] = f"+timeout-ns={proof['frames'] * PERIOD_NS + 150_000_000}"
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
