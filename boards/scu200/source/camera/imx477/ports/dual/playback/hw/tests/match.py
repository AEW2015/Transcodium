#!/usr/bin/env python3
"""Replay independently initialized simulation excerpts on physical yuy8."""
import argparse
from contextlib import ExitStack
from hashlib import file_digest
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from record import CODECS, Recorder, require, replay
from drone_profiles import BASELINE, TUNED
from event_pilot import verify_control
from media import FRAME_BYTES, SOURCE
from media.full_clips import MANIFEST

WINDOWS = tuple(name for name, test in MANIFEST['tests'].items() if not test.get('hardware_only'))


def pairs(folder, test):
    with (folder/'reference.i420').open('rb') as raw, (folder/'playback.yuyv').open('rb') as packed:
        for f, name in ((raw,'raw_sha256'), (packed,'ddr_sha256')):
            require(file_digest(f, 'sha256').hexdigest() == test[name], f'Changed fixture in {folder}')
            f.seek(0)
        for _ in range(30):
            yield raw.read(FRAME_BYTES['padded']), packed.read(FRAME_BYTES['yuyv'])


def check(study, out, device, candidate=None, event_pilot=False, windows=WINDOWS):
    require(not event_pilot or candidate is not None, '--event-pilot requires --candidate')
    require(windows and len(set(windows)) == len(windows), 'Specify each window once')
    profile = TUNED if candidate else BASELINE
    controls = candidate or study/'adapt30/q128'
    if event_pilot:
        # A configurable AXI build can run many mode schedules with the same hash.
        # Verify all selected controls before opening a physical endpoint.
        for label in windows:
            folder = controls/label
            capture = json.loads((folder/'capture.json').read_text())
            require(capture['count'] == 30, f'Need 30 simulated frames for {label}')
            profile = verify_control(folder, capture)
    out.mkdir(parents=True, exist_ok=False)
    evidence = {}
    for label in windows:
        test = MANIFEST['tests'][label]
        baseline = controls/label
        fixture = study/'benchmark/inputs'/label
        dest = out/label
        dest.mkdir()
        with ExitStack() as stack:
            writer = Recorder(dest, 30, stack, profile)
            run = replay(pairs(fixture, test), writer, device=device)
            require(run['frames'] == 30, 'Incomplete hardware replay')
        summary = writer.summary()
        summary['profile'] = writer.parser.profile
        for codec in CODECS:
            with (dest/f'{codec}.ivf').open('rb') as actual, (baseline/f'{codec}.ivf').open('rb') as golden:
                digest = file_digest(actual,'sha256').hexdigest()
                require(digest == file_digest(golden,'sha256').hexdigest(), f'{label} {codec} changed')
            keys = ''.join('K' if r['key'] else 'P' for r in writer.rows[codec])
            summary[codec].update(ivf_sha256=digest, schedule=keys)
        print('HARDWARE_MATCH', label, summary['AV01']['schedule'], summary['AV02']['schedule'], flush=True)
        evidence[label] = summary
    (out/'matches.json').write_text(json.dumps(evidence, indent=2)+'\n')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('out', type=Path)
    p.add_argument('--study', type=Path, default=SOURCE.parent)
    p.add_argument('--device', type=Path)
    p.add_argument('--candidate', type=Path,
                   help='Candidate directory of a 30-frame simulation (defaults to Drone 2 mode)')
    p.add_argument('--event-pilot', action='store_true',
                   help='Require fixed AV1 Event and AV2 Pilot hardware and matching simulation traces')
    p.add_argument('--windows', nargs='+', choices=WINDOWS, default=WINDOWS,
                   help='Replay only the selected 30-frame windows')
    args = p.parse_args()
    check(args.study, args.out, args.device, args.candidate, args.event_pilot, args.windows)
