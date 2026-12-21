#!/usr/bin/env python3
"""Run the exact native P1 V4/V5 LEVEL transfer and malformed-code differential."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

COMMON_TESTS = Path(__file__).resolve().parents[2] / 'quartus/common-pr/tests'
sys.path.insert(0, str(COMMON_TESTS))
from run_v17_equivalence import level

V4_SHA256 = '9d4f5bbe2efdf0ff0308700ae6d46decf0d5abad33c371dfba7b6a4fafc8c367'
V5_SHA256 = 'a41c3540051caf99eb7e5c9a4f0545e867ced67944c44a7ad1b59008d85944a4'


def verify(path, expected):
    path = path.resolve(strict=True)
    with path.open('rb') as stream:
        actual = hashlib.file_digest(stream, 'sha256').hexdigest()
    if actual != expected:
        raise ValueError(f'SHA-256 differs for {path}')
    return path


def verilator_tool(command):
    found = shutil.which(command)
    if not found:
        raise ValueError('Add Verilator to PATH or pass its executable with --verilator')
    binary = Path(found).resolve()
    packaged = binary.parent.parent / 'share/verilator'
    if (packaged / 'include').is_dir():
        os.environ.setdefault('VERILATOR_ROOT', str(packaged))
        executable = binary.with_name('verilator_bin')
        if executable.is_file():
            os.environ.setdefault('VERILATOR_BIN', os.path.relpath(executable, os.environ['VERILATOR_ROOT']))
    return str(binary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('v4', type=Path, help='V4 materialized codec-rtl/prores_coefficients.sv')
    parser.add_argument('v5', type=Path, help='V5 materialized codec-rtl/prores_coefficients.sv')
    parser.add_argument('--verilator', default='verilator')
    args = parser.parse_args()
    try:
        before = verify(args.v4, V4_SHA256)
        after = verify(args.v5, V5_SHA256)
        args.verilator = verilator_tool(args.verilator)
        inputs = {'v16': before, 'v17': after}
        with tempfile.TemporaryDirectory(prefix='hawkeye-native-level-') as scratch:
            level(args, Path(scratch), lambda generation, _: inputs[generation])
        print(f'NATIVE_P1_LEVEL_ONLY_PASS v4={V4_SHA256} v5={V5_SHA256}')
    except (AssertionError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{parser.prog}: {error or "exact LEVEL differential failed"}\n')


if __name__ == '__main__':
    main()
