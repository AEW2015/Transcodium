#!/usr/bin/env python3
"""Run the five independently initialized simulation excerpts on physical yuy8."""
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
from media import FRAME_BYTES, SOURCE
from media.full_clips import MANIFEST


def pairs(folder, test):
    with (folder/'reference.i420').open('rb') as raw, (folder/'playback.yuyv').open('rb') as packed:
        for f, name in ((raw,'raw_sha256'), (packed,'ddr_sha256')):
            require(file_digest(f, 'sha256').hexdigest() == test[name], f'Changed fixture in {folder}')
            f.seek(0)
        for _ in range(30):
            yield raw.read(FRAME_BYTES['padded']), packed.read(FRAME_BYTES['yuyv'])


def check(study, out, device, candidate=None):
    out.mkdir(parents=True, exist_ok=False)
    evidence = {}
    for label, test in MANIFEST['tests'].items():
        if test.get('hardware_only'):
            continue
        baseline = (candidate or study/'adapt30/q128')/label
        fixture = study/'benchmark/inputs'/label
        dest = out/label
        dest.mkdir()
        with ExitStack() as stack:
            writer = Recorder(dest, 30, stack, TUNED if candidate else BASELINE)
            run = replay(pairs(fixture, test), writer, device=device)
            require(run['frames'] == 30, 'Incomplete hardware replay')
        summary = writer.summary()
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
                   help='Use Drone 2 against the candidate directory of a 30-frame simulation')
    args = p.parse_args()
    check(args.study, args.out, args.device, args.candidate)
