#!/usr/bin/env python3
"""Compare V19 and V20 PCIe capture and native SG/BAR cycle behavior."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
from prepare import REPOSITORY, checked_source, digest, manifest
from run_sg_equivalence import rename_once

REPLAY = re.compile(r'V20_RX_CAPTURE_CYCLE_MATCH received=\s*8260 cycle_checks=\s*18150 starts=\s*5 '
                    r'markers=\s*2 data_beats=\s*608 stalls=\s*779 PIO_writes=\s*514\b')
COVERAGE = 'V20_CAPTURE_BITS_BOTH_VALUES RX103,RX133,RX134'


def execute(command, cwd):
    proc = subprocess.run(command, cwd=cwd, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, check=False)
    if proc.returncode:
        print(proc.stdout, end='', file=sys.stderr)
        proc.check_returncode()
    return proc.stdout


def run(args):
    profiles = manifest()['profiles']

    candidate = args.profile

    def source(generation, relative):
        return checked_source(profiles[generation]['project_files'][relative], args.shared_repo)

    for name in ('prepared/pcie/native_sg_writer.sv', 'prepared/emif/hawkeye_host_emif_port.sv', 'codec_fit.sdc'):
        if digest(source('v19', name)) != digest(source(candidate, name)):
            raise ValueError(f'V20 changed a preserved input: {name}')
    with tempfile.TemporaryDirectory(prefix='hawkeye-v20-equivalence-') as temporary:
        scratch = Path(temporary)
        mailbox = 'hawkeye_native_dma_mailbox.sv'
        baseline = source('v20-r4' if candidate == 'v20-r5' else 'v19', mailbox).read_text()
        reference = scratch / 'application_reference.sv'
        reference.write_text(rename_once(baseline, 'module hawkeye_native_dma_mailbox (',
                                         'module hawkeye_native_dma_mailbox_v19 ('))
        program = scratch / 'v20-capture.vvp'
        compile = [args.iverilog, '-g2012', '-DHAWKEYE_DMA_SG=1', '-s', 'v20_capture_equivalence_tb',
                   '-o', str(program)]
        if args.ivl:
            compile += ['-B', str(args.ivl.resolve(strict=True))]
        if candidate in ('v20-r4', 'v20-r5'):
            tb = candidate.replace('-', '_') + '_capture_equivalence_tb.sv'
        else:
            tb = 'v20_capture_equivalence_tb.sv'
        files = (TESTS / tb, reference, source(candidate, mailbox),
                 source(candidate, 'prepared/pcie/native_sg_writer.sv'))
        execute(compile + list(map(str, files)), scratch)
        output = execute([args.vvp, str(program)], scratch)
        coverage = COVERAGE.replace('RX103,', 'RX101,RX103,') if candidate == 'v20-r4' else COVERAGE
        if candidate == 'v20-r5':
            coverage = 'V20_CAPTURE_BITS_BOTH_VALUES RX101,RX103,RX107,RX131,RX133,RX134,RX142,RX145'
        if not REPLAY.search(output) or coverage not in output:
            raise ValueError('V20 capture coverage differs from the checked replay')
        print('\n'.join(line for line in output.splitlines() if line.startswith('V20_')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', choices=('v20', 'v20-r2', 'v20-r3', 'v20-r4', 'v20-r5'), default='v20')
    parser.add_argument('--shared-repo', type=Path, default=REPOSITORY)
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
