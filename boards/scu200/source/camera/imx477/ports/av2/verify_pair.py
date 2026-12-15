#!/usr/bin/env python3
"""Compare staged cam7 RTL records with the actual host parser, model and AVM."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
from contextlib import nullcontext
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
AV2 = HERE.parents[6] / 'codecs/av2'
sys.path.insert(0, str(HERE.parents[1]/'host'))
sys.path.insert(0, str(AV2/'verify'))
from sequence import Encoder, vectors, write_ivf
from cam7 import Parser, RAW_BYTES, TILE_AC


def run(stage, avmdec, *, simulate_only=None, check_only=None, layout=None):
    subprocess.run(['sha256sum', '--quiet', '-c', 'source.sha256'], cwd=stage, check=True)
    # Optional separate simulation and check permit a Verilator toolchain
    # container and a host NumPy environment to share one recording.
    shared = simulate_only or check_only
    if simulate_only:
        simulate_only.mkdir(parents=True)
    with (nullcontext(shared) if shared else TemporaryDirectory(prefix='av2-pair-')) as tmp:
        work = Path(tmp)
        # Add chroma variation to exercise U/V ordering and the padded tails.
        frames = list(vectors(False))
        # A step with zero DC on one 16x16 block distinguishes luma AC.
        # The following inter picture removes it.
        frames[0] = bytearray(frames[0])
        for y in range(96,112):
            frames[0][1920*y+64:1920*y+80] = bytes([96])*8 + bytes([160])*8
        color = bytearray(frames[2])
        for p, value in enumerate((96, 176)):
            start = 1920 * 1088 + p * 960 * 544
            for y in range(120, 184):
                x = start + y*960 + 96
                color[x:x+224] = bytes([value])*224
        frames.append(color)
        fingerprint = hashlib.sha256((stage/'source.sha256').read_bytes()).hexdigest()
        if not check_only:
            (work/'input.i420').write_bytes(b''.join(frames))
            subprocess.run(['verilator', '--cc', '--exe', '--build', '-j', '2', '-Wno-fatal',
                            '--top-module', 'stream_pair', *sorted((stage/'rtl').glob('*.sv')),
                            stage/'platform/stream_pair.sv', HERE/'pair.cpp'], cwd=work, check=True)
            subprocess.run(['obj_dir/Vstream_pair'], cwd=work, check=True)
            (work/'stage.sha256').write_text(fingerprint+'\n')
            if simulate_only:
                return
        elif ((work/'stage.sha256').read_text().strip() != fingerprint or
              (work/'input.i420').read_bytes() != b''.join(frames)):
            raise ValueError('Simulation inputs or stage digest changed')
        paired, stream = Parser(paired=True), Parser(paired=False)
        model = None
        packets, expected = [], bytearray()
        for i, source in enumerate(frames):
            data = (work/f'{i}.cpr7').read_bytes()
            pic = paired.parse(data, 0)
            preview = stream.parse(data, 0)
            if layout is not None and pic.layout != layout:
                raise ValueError(f'Expected layout {layout}, got {pic.layout}')
            if model is None:
                if pic.layout == TILE_AC:
                    from ac_encoder import ACEncoder
                    model = ACEncoder()
                else:
                    model = Encoder()
            index, tile, native, recon = model.encode(source)
            if (pic.raw != source or pic.packet != native or pic.key != (index == 0)
                    or preview.layout != pic.layout or preview.packet != native or preview.raw is not None
                    or pic.sensor_id != 100+i or pic.ticks != 6249107*i+321
                    or not 0 < pic.first_cycles < RAW_BYTES//4 < pic.last_cycles):
                raise ValueError(f'CPR7 round trip mismatch on frame {i}')
            packets.append(pic.packet)
            expected.extend(recon)
            print(f'cam7 layout={pic.layout} frame={i} tile={len(tile)} raw={len(source)} '
                  f'first={pic.first_cycles} last={pic.last_cycles}')
        write_ivf(work/'test.ivf', packets)
        decoded = work/'out.i420'
        proc = subprocess.run([avmdec, '--rawvideo', '-o', decoded, work/'test.ivf'],
                              capture_output=True, check=True)
        if b'Warning' in proc.stderr or decoded.read_bytes() != expected:
            raise ValueError('AVM reconstruction mismatch or warning')
        print('AV2_PAIR_PASS', len(packets), hashlib.sha256(expected).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path)
    parser.add_argument('--avmdec', type=Path, default=AV2/'tools/build/bin/avmdec')
    parser.add_argument('--layout', type=int, choices=(2,3), help='require DC (2) or AC (3)')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--simulate-only', type=Path, metavar='NEW_DIR')
    group.add_argument('--check-only', type=Path, metavar='SIM_DIR')
    args = parser.parse_args()
    run(args.stage.resolve(), args.avmdec.resolve(), simulate_only=args.simulate_only,
        check_only=args.check_only, layout=args.layout)
