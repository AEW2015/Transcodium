#!/usr/bin/env python3
"""Compare the exact Common PR V16 and V17 PCIe and ProRes leaf RTL."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
from prepare import REPOSITORY, checked_source, digest, manifest
from v17_level_lookup import BOOKS, classify, codeword

RX = re.compile(r'V17_RX_CAPTURE_CYCLE_MATCH received=\s*8260 cycle_checks=\s*18150 starts=\s*5 '
                r'markers=\s*2 data_beats=\s*608 stalls=\s*779 PIO_writes=\s*514\b')
LEVEL = 'LEVEL_PREFIX_HANDSHAKE_PASS vectors=145 coefficient_events=555 checked_cycles=3044'


def rename_module(source, name, alias, output):
    text = source.read_text()
    match = f'module {name} ('
    if text.count(match) != 1:
        raise ValueError(f'Expected one module definition for {name}')
    output.write_text(text.replace(match, f'module {alias} ('))
    return output


def vectors():
    initial = '1000001000' + codeword((0, 0, 1), 1)
    for book, selector in zip(BOOKS, (0, 1, 2, 3, 4, 8), strict=True):
        start = initial + codeword((1, 0, 1), selector) + '0' + codeword((2, 0, 1), 1)
        for value in (*range(18), 31, 63):
            yield 0, start + codeword(book, value) + str(value % 2)
    start = initial + codeword((1, 0, 1), 8) + '0' + codeword((2, 0, 1), 1)
    for tail in (*range(16), *range((1 << 18) - 8, 1 << 18)):
        yield 4, start + '0' * 16 + '1' + f'{tail:018b}' + '0'
    yield 3, start + '0' * 22


def trace(command, directory):
    result = subprocess.run(command, cwd=directory, check=True, capture_output=True, text=True)
    print(result.stdout, end='')
    return result.stdout


def capture(args, root, source):
    app = 'hawkeye_native_dma_mailbox.sv'
    writer = 'prepared/pcie/native_sg_writer.sv'
    assert digest(source('v16', writer)) == digest(source('v17', writer))
    reference = rename_module(source('v16', app), Path(app).stem, 'hawkeye_native_dma_mailbox_v16',
                              root / 'reference_application.sv')
    binary = root / 'capture.vvp'
    compile_rx = [args.iverilog, '-g2012', '-DHAWKEYE_DMA_SG=1', '-s', 'v17_capture_equivalence_tb',
                  '-o', str(binary)]
    simulate_rx = [args.vvp]
    if args.ivl:
        compile_rx += ['-B', str(args.ivl)]
        simulate_rx += ['-M', str(args.ivl)]
    paths = [TESTS / 'v17_capture_equivalence_tb.sv', reference, source('v17', app), source('v17', writer)]
    subprocess.run(compile_rx + list(map(str, paths)), cwd=root, check=True)
    replay = trace(simulate_rx + [str(binary)], root)
    if not RX.search(replay):
        raise ValueError('PCIe differential coverage differs from the checked replay')


def level(args, root, source):
    path = 'prepared/codec/prores_coefficients.sv'
    before, after = source('v16', path), source('v17', path)
    expected, checked, overflowing = classify(before.read_text())
    assert expected == after.read_text()
    print(f'LEVEL_PREFIX_CLASSIFIER_PASS accepted_width_codewords={checked} overwide_codewords={overflowing}')
    vector_file = root / 'vectors.txt'
    table = []
    for status, bits in vectors():
        byte_count = (len(bits) + 7) // 8
        assert byte_count <= 16
        table.append(f'{byte_count} {status} {int(bits.ljust(128, "0"), 2):032x}')
    assert len(table) == 145
    vector_file.write_text('\n'.join(table) + '\n')
    reference = rename_module(before, Path(path).stem, 'prores_coefficients_v16', root / 'reference_coefficients.sv')
    target = root / 'obj'
    command = [args.verilator, '--binary', '--timing', '--assert', '--build', '-j', '1',
               '--top-module', 'level_equivalence_tb', '--timescale-override', '1ns/1ps',
               '--Mdir', str(target), str(reference), str(after), str(TESTS / 'level_equivalence_tb.sv')]
    subprocess.run(command, cwd=root, check=True)
    replay = trace([str(target / 'Vlevel_equivalence_tb'), f'+vectors={vector_file}'], root)
    assert LEVEL in replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shared-repo', type=Path, default=REPOSITORY)
    parser.add_argument('--iverilog', default='iverilog')
    parser.add_argument('--vvp', default='vvp')
    parser.add_argument('--ivl', type=Path)
    parser.add_argument('--verilator', default='verilator')
    args = parser.parse_args()
    profiles = manifest()['profiles']

    def source(profile, name):
        return checked_source(profiles[profile]['project_files'][name], args.shared_repo)

    try:
        with tempfile.TemporaryDirectory(prefix='hawkeye-v17-equivalence-') as temporary:
            root = Path(temporary)
            capture(args, root, source)
            level(args, root, source)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
