#!/usr/bin/env python3
"""Collect the matched first P8 access-unit traces and verify board restoration."""

import argparse
import fcntl
from hashlib import sha256 as hash_bytes
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys

from run_sram_campaign import (HERE, WORKSPACE, WORKTREE, check_inputs, ensure_payload_idle, farm_preflight,
                               frame_paths, mounted, programmer_command, sha256, verify_restore, write_table)


BASE = '8cda836b748ff68aa50c9fd2d7aa3cb4bfb0e534184a724fd02407f4aebe3895'
SOURCE = '495d8c6ad6cc54590c5a124268019439047e04e6389b03ff2980e3a156636f04'
PACKET = '09de935038dd195d3a9afc61dd21de7d80b404a7d46cb62e32e52114fced0055'
PROBE = WORKTREE / 'build/hawkeye-integration/p8-transport1440-first-au'


def trace_cdc(report):
    conditions = {'Slow 900mV 100C Model', 'Slow 900mV 0C Model', 'Fast 900mV 100C Model', 'Fast 900mV 0C Model'}
    endpoints = ('stored_diag', 'reads_diag', 'tag_diag')
    crossings = (('request_hold', 'target_request'), ('response_hold', 'source_response'))
    checks = {(instance, launch): {} for instance in endpoints for launch, _ in crossings}
    corner = None
    with report.open() as stream:
        for row in stream:
            if not row.startswith(';'):
                continue
            fields = [value.strip() for value in row.split(';')[1:-1]]
            if not fields:
                continue
            if fields[0].startswith('Max Skew Summary '):
                corner = fields[0].removeprefix('Max Skew Summary ')
                continue
            if fields[0] not in ('set_net_delay', 'set_max_skew') or len(fields) < 6:
                continue
            if not re.fullmatch(r'-?\d+\.\d+', fields[1]):
                continue
            for instance in endpoints:
                if instance not in fields[4] or instance not in fields[5]:
                    continue
                for launch, capture in crossings:
                    if launch in fields[4] and capture in fields[5]:
                        key = ('net delay' if fields[0] == 'set_net_delay' else corner)
                        if key in checks[instance, launch] or key not in conditions | {'net delay'}:
                            raise ValueError(f'Unexpected routed trace CDC result for {instance} {launch}')
                        checks[instance, launch][key] = float(fields[1])
    required = conditions | {'net delay'}
    for (instance, launch), values in checks.items():
        if values.keys() != required or min(values.values()) < 0:
            raise ValueError(f'The reviewed trace CDC did not close for {instance} {launch}: {values}')
    return {f'{instance} {launch}': values for (instance, launch), values in checks.items()}


def validate(image, bundle):
    rows = check_inputs(image, bundle, 1, 8)
    project = image.parent.parent
    seal_path = project / 'source-seal.json'
    if sha256(seal_path) != SOURCE:
        raise ValueError('The candidate source seal differs from the reviewed P8 diagnostic')
    seal = json.loads(seal_path.read_text())
    if seal['base_id'] != BASE:
        raise ValueError('The candidate base differs from the reviewed P8 diagnostic')
    for name, expected in seal['project_inputs'].items():
        path = project / name
        actual = sha256(path)
        if actual != expected and path.suffix == '.qsf':
            original = re.sub(rb'^set_global_assignment -name LAST_QUARTUS_VERSION .*\n', b'',
                              path.read_bytes(), flags=re.M)
            actual = hash_bytes(original).hexdigest()
        if actual != expected:
            raise ValueError(f'Fitted source differs from the reviewed P8 diagnostic at {name}')
    if 'Quartus Prime Assembler was successful' not in image.with_suffix('.asm.rpt').read_text():
        raise ValueError('The diagnostic image did not complete assembly')
    cdc = trace_cdc(image.with_suffix('.sta.rpt'))
    packet, oracle = frame_paths(bundle, 8, 0)
    if packet.stat().st_size != 1945 or sha256(packet) != PACKET or rows[0][5:] != ('pcm1080', 'h264'):
        raise ValueError('The bench needs the pinned first access unit and 1080p AVC fixture')
    with oracle.open('rb') as stream:
        prefix = hash_bytes(stream.read(64)).hexdigest()
    return [rows[0] + (prefix, oracle.stat().st_size)], cdc


def run(image, bundle, output, watch_upload=False):
    rows, cdc = validate(image, bundle)
    launcher = runpy.run_path(str(WORKSPACE / 'jtag-isolated.py'))
    cable_lock = Path.home() / '.cache/quartus-jtag/arria10.lock'
    cable_lock.parent.mkdir(mode=0o700, exist_ok=True)
    output.mkdir(parents=True)
    (output / 'p8-trace-cdc.json').write_text(json.dumps(cdc, indent=2) + '\n')
    with launcher['LEGACY_LOCK'].open('a') as shared, cable_lock.open('a') as selected:
        fcntl.flock(shared, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(selected, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ensure_payload_idle()
        before = farm_preflight(output, 'before')
        command = programmer_command(launcher)
        cases = output / 'jtag-replay.tsv'
        write_table(cases, rows)
        transcript = output / 'campaign.log'
        with transcript.open('xb') as log:
            mode = 'p8-first-au-watch' if watch_upload else 'p8-first-au'
            result = subprocess.run([*command, '-t', mounted(HERE / 'hawkeye_codec_campaign.tcl'), mode,
                                     mounted(image), sha256(image), mounted(output), mounted(cases)],
                                    stdout=log, stderr=subprocess.STDOUT)
        report = transcript.read_text()
        verify_restore(command, output, report, before)
        if 'P8_FIRST_AU_DUMP_PASS' not in report.splitlines():
            raise RuntimeError(f'The board restored without an exact tagged P8 trace, exit {result.returncode}')
        tag = re.findall(r'^P8_FIRST_AU_EXPECTED_TAG (\d+) (\d+) (0)$', report, re.M)
        if len(tag) != 1:
            raise RuntimeError('The restored trace must contain one exact first-frame tag')
        subprocess.run([sys.executable, '-B', str(PROBE / 'compare.py'), str(transcript), '--tag', *tag[0],
                        '--output', str(output / 'p8-first-au-comparison.json')], check=True)
        print('HAWKEYE_P8_FIRST_AU_TRACED_AND_RESTORED', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('bundle', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--watch-upload', action='store_true', help='sample the stored-word counter during upload')
    args = parser.parse_args()
    run(args.image.resolve(), args.bundle.resolve(), args.output.resolve(), args.watch_upload)
