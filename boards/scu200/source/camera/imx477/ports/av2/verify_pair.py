#!/usr/bin/env python3
"""Compare staged cam7 RTL records with the actual host parser, model and AVM."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
AV2 = HERE.parents[6] / 'codecs/av2'
sys.path.insert(0, str(HERE.parents[1]/'host'))
sys.path.insert(0, str(AV2/'verify'))
from sequence import Encoder, vectors, write_ivf
from cam7 import Parser, RAW_BYTES


def run(stage, avmdec):
    subprocess.run(['sha256sum', '--quiet', '-c', 'source.sha256'], cwd=stage, check=True)
    with TemporaryDirectory(prefix='av2-pair-') as tmp:
        work = Path(tmp)
        # Add chroma variation to exercise U/V ordering and the padded tails.
        frames = list(vectors(False))
        color = bytearray(frames[0])
        for p, value in enumerate((96, 176)):
            start = 1920 * 1088 + p * 960 * 544
            for y in range(120, 184):
                x = start + y*960 + 96
                color[x:x+224] = bytes([value])*224
        frames.append(color)
        (work/'input.i420').write_bytes(b''.join(frames))
        subprocess.run(['verilator', '--cc', '--exe', '--build', '-j', '2', '-Wno-fatal',
                        '--top-module', 'stream_pair', *sorted((stage/'rtl').glob('*.sv')),
                        stage/'platform/stream_pair.sv', HERE/'pair.cpp'], cwd=work, check=True)
        subprocess.run(['obj_dir/Vstream_pair'], cwd=work, check=True)
        paired, stream = Parser(paired=True), Parser(paired=False)
        model = Encoder()
        packets, expected = [], bytearray()
        for i, source in enumerate(frames):
            data = (work/f'{i}.cpr7').read_bytes()
            pic = paired.parse(data, 0)
            preview = stream.parse(data, 0)
            index, tile, native, recon = model.encode(source)
            if (pic.raw != source or pic.packet != native or pic.key != (index == 0)
                    or preview.packet != native or preview.raw is not None
                    or pic.sensor_id != 100+i or pic.ticks != 6249107*i+321
                    or not 0 < pic.first_cycles < RAW_BYTES//4 < pic.last_cycles):
                raise ValueError(f'CPR7 round trip mismatch on frame {i}')
            packets.append(pic.packet)
            expected.extend(recon)
            print(f'cam7 frame={i} tile={len(tile)} raw={len(source)} '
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
    args = parser.parse_args()
    run(args.stage.resolve(), args.avmdec.resolve())
