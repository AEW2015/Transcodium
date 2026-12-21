#!/usr/bin/env python3
"""Replay an approved sequence through the public HawkEye C BAR0 utility."""

import argparse
import fcntl
import json
from pathlib import Path
import re
import subprocess
import sys

from run_board_replay import digest, fixture, input_file, log_tool, require, stage_packets, verify_captures


IDENTITY = re.compile(r'^generation=(\d+) persona=(\d+) control=0x[0-9a-f]+$', re.M)
COMPLETION = re.compile(r'^stream=(\d+) sequence=(\d+) generation=(\d+) bytes=(\d+) keyframe=(\d+) '
                        r'upload_and_stage_ns=(\d+) submit_to_fenced_status_ns=(\d+) fetch_and_release_ns=(\d+)$', re.M)


def identify(args, binary, resource, persona, generation):
    log = args.output/'info.log'
    code, text = log_tool([str(binary), str(resource), 'info'], log, 30)
    result = IDENTITY.findall(text)
    require(code == 0 and result == [(str(generation), str(persona))], f'BAR0 image identity differs. See {log}')


def collect_frame(args, binary, resource, stream, persona, generation, layout, frame):
    sequence = frame['sequence']
    path = args.output/f'input-{sequence}.bin'
    capture = args.output/f'capture-{sequence}.bin'
    subcommand = {'pcm1440': 'frame-pcm1440', 'av1-1440p': 'frame-av1-1440p'}.get(layout, 'frame')
    values = [stream, sequence, frame['pts'], frame['dts'], frame['random_access'], path, capture]
    if layout == 'pcm1440':
        values += [persona, frame['encoded_size'], frame['keyframe']]
    elif layout == 'av1-1440p':
        values += [frame['encoded_size'], frame['keyframe']]
    log = args.output/f'frame-{sequence}.log'
    command = [str(binary), str(resource), subcommand, *map(str, values)]
    code, text = log_tool(command, log, args.timeout)
    matches = COMPLETION.findall(text)
    require(code == 0 and len(matches) == 1, f'missing exact BAR0 completion record. See {log}')
    row = list(map(int, matches[0]))
    require(row[:4] == [stream, sequence, generation, frame['encoded_size']] and
            (frame['keyframe'] is None or row[4] == frame['keyframe']), f'BAR0 completion does not match fixture. See {log}')
    result, = verify_captures(args.output, [frame])
    return result | dict(zip(('upload_and_stage_ns', 'submit_to_fenced_status_ns', 'fetch_and_release_ns'), row[5:]))


def run(args):
    args.output = args.output.resolve()
    require(not args.output.exists() and args.output.parent.is_dir(), 'output must be a new directory')
    binary = input_file(args.replay_binary, args.replay_sha256)
    asset = fixture(args.manifest, args.manifest_sha256, 'none', False)
    persona, generation, stream, layout, frames = asset
    pcm_personas = (3, 4, 6, 7, 8, 9)
    require((layout in ('pcm1080', 'pcm1440')) == (persona in pcm_personas), 'layout and replay transport persona disagree')
    require(all(not frame['prefix'] for frame in frames), 'BAR0 batch expects entire encoded pictures')
    if layout == 'pcm1440':
        require(stream == 0 and all(frame['keyframe'] is not None for frame in frames),
                '1440p PCM replay requires stream zero and an exact keyframe flag for every picture')
    plan = {'transport': 'pcie-pio', 'mode': 'serial fixture replay', 'persona_id': persona, 'generation': generation,
            'stream': stream, 'layout': layout, 'frame_count': len(frames), 'fixture_sha256': args.manifest_sha256,
            'replay_executable_sha256': args.replay_sha256}
    if not args.execute:
        return plan | {'executed': False}
    resource = args.resource0.resolve(strict=True)
    require(resource.is_file() and resource.name == 'resource0', 'select the actual PCI resource0 file')
    require(args.bench_lock.is_file(), 'provide the existing shared device lock file')
    with args.bench_lock.open('rb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(digest(binary) == args.replay_sha256, 'replay binary changed before device access')
        args.output.mkdir()
        stage_packets(args.output, asset)
        completed = []
        error = None
        try:
            identify(args, binary, resource, persona, generation)
            for frame in frames:
                completed.append(collect_frame(args, binary, resource, stream, persona, generation, layout, frame))
        except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
            error = str(exc) or type(exc).__name__
        receipt = plan | {'executed': True, 'matched_captures': completed, 'error': error}
        (args.output/'receipt.json').write_text(json.dumps(receipt, indent=2)+'\n')
    require(error is None, f'BAR0 replay failed. See {args.output / "receipt.json"}')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--replay-binary', type=Path, required=True)
    parser.add_argument('--replay-sha256', required=True)
    parser.add_argument('--resource0', type=Path, required=True)
    parser.add_argument('--bench-lock', type=Path, required=True)
    parser.add_argument('--timeout', type=int, default=180, help='per-picture timeout in seconds')
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    try:
        require(args.timeout > 0, 'timeout must be positive')
        print(json.dumps(run(args), indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f'{parser.prog}: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
