#!/usr/bin/env python3
"""Run the frozen Common PR V13 versus V14 SG start test without Quartus IP."""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

RECIPE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RECIPE))
from prepare import REPOSITORY, checked_source, manifest

EXPECTED = (8238, 17839, 5, 2, 608, 778, 514)
REPLAY = re.compile(r'V14_SG_CYCLE_MATCH received=\s*(\d+) cycle_checks=\s*(\d+) starts=\s*(\d+) '
                    r'markers=\s*(\d+) data_beats=\s*(\d+) stalls=\s*(\d+) PIO_writes=\s*(\d+)')


def rename_once(text, pattern, replacement):
    if text.count(pattern) != 1:
        raise ValueError(f'Expected one baseline designation: {pattern}')
    return text.replace(pattern, replacement)


def run(repository, compiler, runtime, ivl):
    profiles = manifest()['profiles']
    mailbox = 'hawkeye_native_dma_mailbox.sv'
    baseline = profiles['v13']['project_files']
    candidate = profiles['v14']['project_files']
    app = checked_source(baseline[mailbox], repository).read_text()
    app = rename_once(app, 'module hawkeye_native_dma_mailbox (', 'module hawkeye_native_dma_mailbox_v13 (')
    app = rename_once(app, 'native_sg_writer scatter (', 'native_sg_writer_v13 scatter (')
    writer = checked_source(baseline['inputs/board/native_sg_writer.sv'], repository).read_text()
    writer = rename_once(writer, 'module native_sg_writer (', 'module native_sg_writer_v13 (')
    with tempfile.TemporaryDirectory(prefix='hawkeye-sg-equivalence-') as scratch:
        root = Path(scratch)
        paths = [root / 'baseline_application.sv', root / 'baseline_writer.sv']
        paths[0].write_text(app)
        paths[1].write_text(writer)
        paths += [checked_source(candidate[mailbox], repository),
                  checked_source(candidate['prepared/pcie/native_sg_writer.sv'], repository)]
        image = root / 'sg-start.vvp'
        build = [compiler, '-g2012', '-DHAWKEYE_DMA_SG=1', '-s', 'sg_start_equivalence_tb', '-o', str(image)]
        simulate = [runtime]
        if ivl:
            build += ['-B', str(ivl)]
            simulate += ['-M', str(ivl)]
        subprocess.run(build + [str(RECIPE / 'tests/sg_start_equivalence_tb.sv'), *map(str, paths)], check=True)
        result = subprocess.run(simulate + [str(image)], check=True, stdout=subprocess.PIPE, text=True)
        print(result.stdout, end='')
        match = REPLAY.search(result.stdout)
        if not match or tuple(map(int, match.groups())) != EXPECTED:
            raise ValueError('SG differential coverage differs from the pinned directed replay')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shared-repo', type=Path, default=REPOSITORY)
    parser.add_argument('--iverilog', default='iverilog')
    parser.add_argument('--vvp', default='vvp')
    parser.add_argument('--ivl', type=Path)
    args = parser.parse_args()
    try:
        run(args.shared_repo, args.iverilog, args.vvp, args.ivl)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
