#!/usr/bin/env python3
"""Enable Q-context 1 intra distributions in the private adaptive replay RTL.

Run after drone_quant.py. The caller enables ADAPTIVE and signals CDF updates.
Both Q104 and Q128 use these exact initial distributions and update rates.
"""
import argparse
from pathlib import Path
import re


# AV2 §9 default_txb_skip_cdf[1][0][2][0] and [1][0][1][6:9].
# AVM v1.0.0 av2/common/entropy_inits_coeffs.h av2_default_txb_skip_cdfs
# supplies each AVM_PARA2 offset triplet. Binary shifts start at (4, 5, 6).
SKIPS = ((31362, (-1, 0, 0)), (5031, (0, 0, 0)),
         (16054, (-1, -1, -1)), (27047, (0, -1, 0)))


def overlay(syntax, tables):
    if "wire q1 = 1'b1;" not in syntax or 'key ? 31362 :' not in syntax:
        raise ValueError('Expected drone_quant.py context 1 syntax')
    # Leave Y and U inter rows 107..110 intact. Spare contexts 119..122
    # provide the intra rows. V is indexed by U activity for both pictures.
    old = """ZERO: tok_row <= plane == 0 ? 7'd107 :
                                 plane == 1 ? 7'd108 + 7'(u_ctx) :"""
    new = """ZERO: tok_row <= plane == 0 ? (key ? 7'd119 : 7'd107) :
                                 plane == 1 ? (key ? 7'd120 : 7'd108) + 7'(u_ctx) :"""
    if syntax.count(old) != 1:
        raise ValueError('Unexpected adaptive syntax row selection')
    # Mode distributions 94..96 are quantizer-independent. Copy their
    # complete CDF and update rates into the unused Q1 mode addresses.
    rows = dict(re.findall(r'^ +([0-9]+): (\{rates, initial_cdf\} = .*;)$',
                           tables, re.MULTILINE))
    extra = {128+i: rows[str(i)] for i in (94, 95, 96)}
    for address, (cdf, offsets) in enumerate(SKIPS, 128+119):
        shifts = [4+i+v for i,v in enumerate(offsets)]
        rates = ', '.join(f"4'd{x}" for x in reversed(shifts))
        extra[address] = f"{{rates, initial_cdf}} = {{{rates}, 90'd0, 15'd{cdf}}};"
    marker = "            default: {rates, initial_cdf} = '0;"
    if tables.count(marker) != 1 or any(str(i) in rows for i in extra):
        raise ValueError('Unexpected or already modified adaptive CDF bank')
    lines = ''.join(f'            {i}: {row}\n' for i,row in extra.items())
    return syntax.replace(old, new), tables.replace(marker, lines+marker)


def stage(folder):
    folder = Path(folder).resolve(strict=True)
    files = (folder/'av2_syntax.sv', folder/'av2_adaptive_tables.sv')
    if folder.parts[-2:] != ('probe', 'rtl') or any(
            f.is_symlink() or f.stat().st_nlink != 1 for f in files):
        raise ValueError('Pass private copies under probe/rtl')
    updated = overlay(*(f.read_text() for f in files))
    for path, data in zip(files, updated):
        path.write_text(data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rtl', type=Path)
    stage(parser.parse_args().rtl)
