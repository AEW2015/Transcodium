#!/usr/bin/env python3
"""Time the staged cam8 request FIFO, planar converter and both encoders."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]/'host'))
from av2_benchmark import packets, require
from av2_packet import packet
from cam8 import Parser, RAW_BYTES, PROFILE, PROFILE_MOTION, PROFILE_BURST, PROFILE_DETAIL


def compare(args, work):
    indices = args.frames[:-1] if args.expect_overflow else args.frames
    count = args.source.stat().st_size // RAW_BYTES
    wanted = set(indices)

    def selected(path, codec):
        if not path:
            return {}
        return {i: payload for i, payload in enumerate(packets(path, codec, count)) if i in wanted}

    av1, av2 = selected(args.av1, 'AV01'), selected(args.av2, 'AV02')
    parser = Parser()
    motion = (args.stage/'motion.txt').exists()
    burst = (args.stage/'burst.txt').exists()
    detail = (args.stage/'detail.txt').exists()
    expected = PROFILE_DETAIL if detail else PROFILE_BURST if burst else PROFILE_MOTION if motion else PROFILE
    with args.source.open('rb') as src:
        for n, i in enumerate(indices):
            pic = parser.parse((work/f'{i}.cpr8').read_bytes(), 0)
            require(parser.profile == expected, 'Wrong AV2 profile')
            src.seek(i*RAW_BYTES)
            require(pic.raw == src.read(RAW_BYTES), f'Raw mismatch at {i}')
            require((pic.sensor_id, pic.ticks) == (n+1, i*2333*12000*1875//8400),
                    f'Wrong sensor metadata at {i}')
            if args.av1:
                require(pic.av1.packet == av1[i], f'AV1 packet mismatch at {i}')
            if pic.av2.key:
                anchor = i
            if args.av2:
                # A sparse replay advances the parser by one picture per
                # selected frame. Restore the original order hint for IVF.
                tile = pic.av2.packet[-pic.av2.tile_bytes:]
                require(packet(tile, i-anchor, ac=True, motion=motion) == av2[i], f'AV2 packet mismatch at {i}')
    print(f'CAM8_TIMED_PASS raw={len(indices)} av1={len(av1)} av2={len(av2)} '
          f'expected_overflow={args.expect_overflow}')


def run(args):
    stage = args.stage.resolve()
    require((stage/'dual.txt').read_text().strip() == 'cam8', 'Expected staged cam8')
    subprocess.run(['sha256sum', '--quiet', '-c', 'source.sha256'], cwd=stage, check=True)
    size = args.source.stat().st_size
    require(size % RAW_BYTES == 0 and 0 <= args.frames[0] and args.frames[-1] < size//RAW_BYTES
            and args.frames == sorted(set(args.frames)), 'Need increasing in-range I420 frame indices')
    require(0 < args.service <= 65536 and args.jobs > 0, 'Invalid service interval or job count')
    extra = []
    if args.depth is not None:
        d = args.depth
        require(2 <= d <= 1048576 and not d & (d-1), 'Depth must be a power of two in 2..1048576')
        extra.append(f'-DTEST_DEPTH={d}')
    with TemporaryDirectory(prefix='cam8-timed-') as temp:
        work = Path(temp)
        build = ['verilator', '--cc', '--exe', '--build', '-j', str(args.jobs), '-Wno-fatal',
                 '--top-module', 'cam8_replay', *extra, *sorted((stage/'rtl').glob('*.sv')),
                 stage/'camera/rtl/imx477_av1_source.sv', stage/'platform/stream_pair.sv',
                 stage/'platform/imx477_av1_request.sv', HERE/'cam8_replay.sv', HERE/'drive.cpp']
        log = subprocess.run(build, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if log.returncode:
            sys.stderr.write(log.stdout)
            log.check_returncode()
        subprocess.run([work/'obj_dir/Vcam8_replay', args.source.resolve(), '1' if args.burst else '2',
                        str(args.service), str(int(args.expect_overflow)), *map(str, args.frames)],
                       cwd=work, check=True)
        compare(args, work)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path)
    parser.add_argument('--source', required=True, type=Path, help='padded 1920x1088 planar I420')
    parser.add_argument('--frames', required=True, type=int, nargs='+', help='zero-based frame indices')
    parser.add_argument('--burst', action='store_true', help='one input word every clock instead of two')
    parser.add_argument('--depth', type=int, help='override staged XPM depth in 32-bit camera words')
    parser.add_argument('--service', type=int, default=1, help='clocks per accepted 8-byte output beat')
    parser.add_argument('--expect-overflow', action='store_true', help='require FIFO fault on final frame')
    parser.add_argument('--av1', type=Path, help='optional original AV01 IVF reference')
    parser.add_argument('--av2', type=Path, help='optional original AV02 IVF reference')
    parser.add_argument('-j', '--jobs', type=int, default=2, help='Verilator build parallelism')
    run(parser.parse_args())
