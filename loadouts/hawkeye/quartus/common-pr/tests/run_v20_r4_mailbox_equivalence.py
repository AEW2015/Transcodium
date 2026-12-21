#!/usr/bin/env python3
"""Compare the exact pre-cut and R4 static mailbox at the DDR and PR boundaries."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

BEFORE = '7da4b651998dc8db4aacd3d177c097b6d0820e0a240cfe40dd9c0514b382e950'
AFTER = 'adf4d5efa18451b78e4301b638870f53556aad12381ff893798d434fc336f3e6'
PACKAGE = 'e625a8dcf3eb08c041099c30276039fba4decc0f96b0867a68d258e0f4d2c8de'
TB = 'a0d2ce98fd9a02e91b75f37bbb595f3de42e1b6171970392b40282201c3a39a0'
EXPECTED = (
    'MAILBOX_CAPTURE_CYCLE_MATCH active=01 cycles=419 requests=93 responses=93 transfers=4 blocked=16 swaps=1 pr_words=2',
    'MAILBOX_CAPTURE_CYCLE_MATCH active=11 cycles=428 requests=93 responses=93 transfers=5 blocked=20 swaps=1 pr_words=2',
    'MAILBOX_CAPTURE_CYCLE_MATCH active=10 cycles=428 requests=93 responses=93 transfers=5 blocked=20 swaps=1 pr_words=2',
    'MAILBOX_CAPTURE_PROOF_PASS modes=3',
)


def checked(path, pin):
    path = path.resolve(strict=True)
    with path.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != pin:
            raise ValueError(f'SHA-256 differs for {path}')
    return path


def simulator(command):
    found = shutil.which(command)
    if not found:
        raise ValueError('Add Verilator to PATH or supply --verilator')
    binary = Path(found).resolve()
    environment = os.environ.copy()
    packaged = binary.parent.parent / 'share/verilator'
    if (packaged / 'include').is_dir():
        environment.setdefault('VERILATOR_ROOT', str(packaged))
        executable = binary.with_name('verilator_bin')
        if executable.is_file():
            environment.setdefault('VERILATOR_BIN', os.path.relpath(executable, environment['VERILATOR_ROOT']))
    return str(binary), environment


def execute(command, cwd, environment):
    result = subprocess.run(command, cwd=cwd, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if result.returncode:
        print(result.stdout, end='')
        result.check_returncode()
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_before', type=Path)
    parser.add_argument('source_after', type=Path)
    parser.add_argument('frame_package', type=Path)
    parser.add_argument('--verilator', default='verilator')
    args = parser.parse_args()
    try:
        before = checked(args.source_before, BEFORE)
        after = checked(args.source_after, AFTER)
        package = checked(args.frame_package, PACKAGE)
        test = checked(Path(__file__).with_name('v20_r4_mailbox_capture_tb.sv'), TB)
        tool, environment = simulator(args.verilator)
        with tempfile.TemporaryDirectory(prefix='hawkeye-mailbox-capture-') as directory:
            scratch = Path(directory)
            old = scratch / 'hawkeye_control_mailbox_reference.sv'
            anchor = 'module hawkeye_control_mailbox #('
            content = before.read_text()
            if content.count(anchor) != 1:
                raise ValueError('Expected one baseline mailbox module')
            old.write_text(content.replace(anchor, 'module hawkeye_control_mailbox_reference #('))
            command = [tool, '--binary', '--timing', '--assert', '--top-module', 'mailbox_capture_tb',
                       '--timescale-override', '1ns/1ps', '--build', '-j', '1', '--Mdir', str(scratch / 'obj'), '-Wno-fatal',
                       *map(str, (package, old, after, test))]
            execute(command, scratch, environment)
            replay = execute([str(scratch / 'obj/Vmailbox_capture_tb')], scratch, environment)
        if not all(line in replay.splitlines() for line in EXPECTED):
            raise ValueError('Mailbox replay coverage differs from the pinned test')
        print('\n'.join(EXPECTED))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
