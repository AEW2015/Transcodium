#!/usr/bin/env python3
"""Run the P1 BAR completion-cycle differential against the two pinned HDL leaves."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

TEST = Path(__file__).with_name('bar_completion_tb.sv')
SOURCE_PINS = {
    'reference': '02405b9a519caef6fd63c6c52b5d513c5d986ba6e83c32e729fadde97e03ff3f',
    'candidate': 'ecaf207da275a716726b4284fee705f64fe88ebf7d3caea680adc1f8c2241409',
    'sg_writer': '622c0e39ab44cadfc36f15ca90ae63bebdf54d8171f445b68c41e25d995a1e95',
}
EXPECTED = {
    'cycles': 1417, 'offered': 1050, 'completions': 1048, 'replacements': 1031,
    'full_rejects': 13, 'stalled': 13, 'sg_beats': 161, 'sg_deferred': 34,
    'posted': 4, 'reset_flushes': 2, 'config_paused': 6,
    'local_3dw': 237, 'h2c_3dw': 17, 'c2h_3dw': 19, 'pio_3dw': 256,
    'local_4dw': 226, 'h2c_4dw': 17, 'c2h_4dw': 19, 'pio_4dw': 259,
}


def checked(path, name):
    path = path.resolve(strict=True)
    if hashlib.sha256(path.read_bytes()).hexdigest() != SOURCE_PINS[name]:
        raise ValueError(f'SHA-256 mismatch in pinned {name} RTL')
    return path


def run(args):
    sources = {name: checked(getattr(args, name), name) for name in SOURCE_PINS}
    with tempfile.TemporaryDirectory(prefix='hawkeye-p1-bar-completion-') as scratch:
        directory = Path(scratch)
        before = sources['reference'].read_text()
        original = 'module hawkeye_native_dma_mailbox ('
        if before.count(original) != 1:
            raise ValueError('Reference module name changed')
        reference = directory / 'reference.sv'
        reference.write_text(before.replace(original, 'module hawkeye_native_dma_mailbox_reference ('))
        program = directory / 'bar_completion.vvp'
        compile = [args.iverilog, '-g2012', '-DHAWKEYE_DMA_SG=1', '-s', 'bar_completion_tb',
                   '-o', str(program)]
        if args.ivl:
            compile += ['-B', str(args.ivl.resolve(strict=True))]
        compile += [str(file) for file in (TEST, reference, sources['candidate'], sources['sg_writer'])]
        subprocess.run(compile, check=True)
        result = subprocess.run([args.vvp, str(program)], check=True, capture_output=True, text=True)
        traces = [line for line in result.stdout.splitlines() if line.startswith('BAR_COMPLETION_')]
        metrics = {name: int(val) for name, val in re.findall(r'(\w+)=(\d+)', '\n'.join(traces))}
        if len(traces) != 2 or any(metrics.get(name) != val for name, val in EXPECTED.items()):
            raise ValueError('Cycle differential coverage differs from the pinned replay')
        print('\n'.join(traces))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('sg_writer', type=Path)
    parser.add_argument('--iverilog', default='iverilog')
    parser.add_argument('--vvp', default='vvp')
    parser.add_argument('--ivl', type=Path)
    args = parser.parse_args()
    try:
        run(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
