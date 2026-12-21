#!/usr/bin/env python3
"""Compare Common PR V18 and V19 PIO reply and PCIe capture cycle behavior."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
from prepare import REPOSITORY, checked_source, digest, manifest
from run_sg_equivalence import rename_once

PCI = re.compile(r'V19_RX_CAPTURE_CYCLE_MATCH received=\s*8260 cycle_checks=\s*18150 starts=\s*5 '
                 r'markers=\s*2 data_beats=\s*608 stalls=\s*779 PIO_writes=\s*514\b')
PIO = ('PIO_REPLY_SPLIT_DIFF_PASS cycles=793 read_lanes=9 writes=8 errors=5 '
       'stalled_request_cycles=315 valid_cycles=150')


def source(profile, name, repository):
    return checked_source(profile['project_files'][name], repository)


def renamed(path, module, alternate, output):
    original = f'module {module} ('
    output.write_text(rename_once(path.read_text(), original, f'module {alternate} ('))
    return output


def execute(command, cwd, environment=None):
    run = subprocess.run(command, cwd=cwd, env=environment, text=True, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, check=False)
    if run.returncode:
        print(run.stdout, file=sys.stderr, end='')
        run.check_returncode()
    return run.stdout


def pcie(args, root, before, after):
    writer = 'prepared/pcie/native_sg_writer.sv'
    assert digest(before(writer)) == digest(after(writer))
    path = 'hawkeye_native_dma_mailbox.sv'
    reference = renamed(before(path), Path(path).stem, 'hawkeye_native_dma_mailbox_v18',
                        root / 'reference_application.sv')
    output = root / 'capture.vvp'
    build = [args.iverilog, '-g2012', '-DHAWKEYE_DMA_SG=1', '-s', 'v19_capture_equivalence_tb', '-o', str(output)]
    if args.ivl:
        build += ['-B', str(args.ivl.resolve(strict=True))]
    files = (TESTS / 'v19_capture_equivalence_tb.sv', reference, after(path), after(writer))
    execute(build + list(map(str, files)), root)
    text = execute([args.vvp, str(output)], root)
    if not PCI.search(text):
        raise ValueError('PCIe differential coverage differs from the pinned replay')
    return '\n'.join(line for line in text.splitlines() if line.startswith('V19_'))


def pio(args, root, before, after, package_name):
    path = 'hawkeye_host_emif_port.sv'
    reference = renamed(before(f'inputs/common/shell/{path}'), Path(path).stem, 'hawkeye_host_emif_port_reference',
                        root / 'reference_pio.sv')
    assert digest(before(package_name)) == digest(after(package_name))
    build = [args.verilator, '--binary', '--timing', '--assert', '-Wno-fatal', '-j', '1',
             '--top-module', 'pio_reply_equivalence_tb', '--Mdir', str(root / 'pio-obj')]
    files = (after(package_name), reference, after(f'prepared/emif/{path}'), TESTS / 'pio_reply_equivalence_tb.sv')
    execute(build + list(map(str, files)), root, os.environ.copy())
    text = execute([str(root / 'pio-obj/Vpio_reply_equivalence_tb')], root)
    if PIO not in text:
        raise ValueError('Bank A PIO differential coverage differs from the pinned replay')
    return PIO


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shared-repo', type=Path, default=REPOSITORY)
    parser.add_argument('--iverilog', default='iverilog')
    parser.add_argument('--vvp', default='vvp')
    parser.add_argument('--ivl', type=Path)
    parser.add_argument('--verilator', default='verilator')
    args = parser.parse_args()
    profiles = manifest()['profiles']
    previous, current = (profiles[key] for key in ('v18', 'v19'))

    def before(name):
        return source(previous, name, args.shared_repo)

    def after(name):
        return source(current, name, args.shared_repo)

    package, = [name for name in current['project_files'] if name.endswith('/hawkeye_mem_pkg.sv')]
    try:
        with tempfile.TemporaryDirectory(prefix='hawkeye-v19-equivalence-') as temp:
            root = Path(temp)
            print(pcie(args, root, before, after))
            print(pio(args, root, before, after, package))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
