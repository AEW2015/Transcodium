#!/usr/bin/env python3
"""Extract 8-bit AV1 quantizer steps and generate exact-divider reciprocals."""

import argparse
from hashlib import sha256
from pathlib import Path
import re


SOURCE_SHA256 = 'b8f70be8089957164736b6a1a6258d6e0db4ac72c0a5900e1e8048102d8e1834'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='libaom 3.8.2 av1/common/quant_common.c')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    source = args.source.read_bytes()
    if sha256(source).hexdigest() != SOURCE_SHA256:
        parser.error('libaom source differs from the checked 3.8.2 reference')
    with args.output.open('w') as output:
        output.write('// Copyright (c) 2016, Alliance for Open Media. All rights reserved.\n'
                     '// AV1 8-bit steps from libaom 3.8.2, see LICENSE.libaom.\n'
                     '// Values contain {step[10:0], floor(2^21 / step)[19:0]}.\n\n')
        for name in ('dc', 'ac'):
            array = re.search(rf'{name}_qlookup_QTX\[QINDEX_RANGE\] = \{{\s*([0-9,\s]+)\}};', source.decode())[1]
            steps = [int(value) for value in re.findall(r'\d+', array)]
            if len(steps) != 256 or min(steps) < 4 or max(steps) >= 2048:
                raise ValueError('unexpected quantizer step table')
            output.write(f"localparam logic [30:0] {name.upper()}_QUANT [0:255] = '{{\n")
            for start in range(0, 256, 8):
                ending = ',' if start + 8 < 256 else ''
                entries = [f"31'h{(step << 20) | ((1 << 21) // step):08x}" for step in steps[start:start+8]]
                output.write('    ' + ', '.join(entries) + ending + '\n')
            output.write('};\n' + ('\n' if name == 'dc' else ''))


if __name__ == '__main__':
    main()
