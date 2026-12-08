#!/usr/bin/env python3
"""Probe fixed words in the P8 input aperture on an exact board control."""

import argparse
import fcntl
from pathlib import Path
import re
import runpy
import subprocess

from run_sram_campaign import (HERE, WORKSPACE, ensure_payload_idle, farm_preflight, mounted, programmer_command,
                               sha256, verify_restore)


CONTROL_IMAGES = {
    'cf6b2cca527cbd9a8a1eb3e86666a29cd91c0e4b036806a00e07e8b8676bdbcf',
    '9e7889eddc95b9388557a192dc2f9b7a3c8a3d1b496eea089b332035ad02b3e9',
}


def run(image, output):
    digest = sha256(image)
    if digest not in CONTROL_IMAGES:
        raise ValueError('The word probe requires one of the two exact HEVC to AVC SRAM controls')
    launcher = runpy.run_path(str(WORKSPACE / 'jtag-isolated.py'))
    cable_lock = Path.home() / '.cache/quartus-jtag/arria10.lock'
    cable_lock.parent.mkdir(mode=0o700, exist_ok=True)
    output.mkdir(parents=True)
    with launcher['LEGACY_LOCK'].open('a') as shared, cable_lock.open('a') as cable:
        fcntl.flock(shared, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(cable, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ensure_payload_idle()
        before = farm_preflight(output, 'before')
        command = programmer_command(launcher)
        transcript = output / 'campaign.log'
        with transcript.open('xb') as log:
            result = subprocess.run([*command, '-t', mounted(HERE / 'hawkeye_codec_campaign.tcl'),
                                     'p8-ddr-words', mounted(image), digest, mounted(output)],
                                    stdout=log, stderr=subprocess.STDOUT)
        report = transcript.read_text()
        verify_restore(command, output, report, before)
        rows = re.findall(r'^HAWKEYE_P8_DDR_WORD .+$', report, re.M)
        if result.returncode or len(rows) != 21 or 'HAWKEYE_P8_DDR_WORD_PROBE_COMPLETE' not in report:
            raise RuntimeError('The restored P8 campaign did not verify all word probes')
        print('\n'.join(rows), flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('image', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    run(args.image.resolve(), args.output.resolve())
