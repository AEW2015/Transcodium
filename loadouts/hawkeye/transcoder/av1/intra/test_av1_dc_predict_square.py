#!/usr/bin/env python3
"""Compare both square 8-bit DC_PRED sizes against the four libaom C modes."""

import argparse
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verilator', default='verilator')
    parser.add_argument('--libaom', type=Path, required=True, help='libaom 3.8.2 static reference library')
    args = parser.parse_args()
    flags = f'{shlex.quote(str(args.libaom.resolve(strict=True)))} -lm -lpthread'
    with TemporaryDirectory(prefix='hawkeye-av1-dc-pred-') as temp:
        for size in (16, 32):
            obj = Path(temp) / f'obj-{size}'
            command = [args.verilator, '--cc', '--exe', '--build', '-Wall', '-j', '2',
                       '--top-module', 'av1_dc_predict_square', '--Mdir', obj, f'-GSIZE={size}',
                       '-CFLAGS', f'-DDC_SIZE={size}', '-LDFLAGS', flags,
                       HERE / 'av1_dc_predict_square.sv', HERE / 'av1_dc_predict_square_tb.cpp']
            subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
            subprocess.run([obj / 'Vav1_dc_predict_square'], check=True)


if __name__ == '__main__':
    main()
