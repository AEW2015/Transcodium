#!/usr/bin/env python3
"""Replay HawkEye over JTAG with an explicit cable, pinned fixture and shared lock."""

import argparse
import fcntl
from hashlib import file_digest
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
P8_PACKET = '09de935038dd195d3a9afc61dd21de7d80b404a7d46cb62e32e52114fced0055'
CAPACITY = {'av1': 65536, 'pcm1080': 0x4c0000, 'pcm1440': 0x800000, 'av1-1440p': 65536}
BOARD_ID = '02E240DD'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as source:
        return file_digest(source, 'sha256').hexdigest()


def checked_digest(value):
    require(isinstance(value, str) and re.fullmatch(r'[a-f0-9]{64}', value), 'expected a lowercase SHA-256 hex digest')
    return value


def integer(value, minimum, maximum, label):
    require(type(value) is int and minimum <= value <= maximum, f'invalid {label}')
    return value


def input_file(value, checksum):
    path = Path(value).resolve(strict=True)
    require(path.is_file() and digest(path) == checked_digest(checksum), f'artifact SHA-256 mismatch for {path}')
    return path


def image(option):
    if option is None:
        return None
    path, expected = option
    sof = input_file(path, expected)
    require(sof.suffix.lower() == '.sof' and not any(char in str(sof) for char in ';@\r\n'), 'invalid SRAM image path')
    return sof, expected


def fixture(path, expected_digest, mode, watch):
    verified = input_file(path, expected_digest)
    spec = json.loads(verified.read_text())
    persona = integer(spec['persona_id'], 1, 255, 'persona ID')
    generation = integer(spec['generation'], 1, 0xffffffff, 'persona generation')
    stream = integer(spec.get('stream', 0), 0, 1, 'stream')
    layout = spec['layout']
    require(layout in CAPACITY and isinstance(spec['frames'], list) and spec['frames'], 'invalid or empty fixture')
    hevc1440 = layout == 'av1-1440p'
    require(hevc1440 == (persona == 10), 'persona 10 requires the av1-1440p layout')
    if hevc1440:
        require(stream == 0 and spec.get('output_size', [2560, 1440]) == [2560, 1440],
                'persona 10 requires stream zero and a 2560 by 1440 output fixture')
    input_capacity = 65536 if hevc1440 else 0x800000
    frames = []
    for sequence, frame in enumerate(spec['frames']):
        source = input_file(verified.parent / frame['input'], frame['input_sha256'])
        size = source.stat().st_size
        require(0 < size and (size + 3) // 4 * 4 <= input_capacity, f'padded input exceeds replay window at sequence {sequence}')
        prefix = frame.get('capture_prefix', 0)
        require(type(prefix) is int and (prefix == 0 or (prefix == 64 and layout in ('pcm1080', 'pcm1440'))),
                'invalid prefix capture length')
        keyframe = integer(frame['keyframe'], 0, 1, 'keyframe flag') if 'keyframe' in frame else None
        require(not hevc1440 or keyframe is not None, 'persona 10 requires an exact keyframe flag')
        frames.append({'sequence': sequence, 'pts': integer(frame['pts'], 0, 0xffffffffffffffff, 'PTS'),
                       'dts': integer(frame['dts'], 0, 0xffffffffffffffff, 'DTS'),
                       'random_access': integer(frame['random_access'], 0, 1, 'random access flag'),
                       'input': source, 'input_sha256': frame['input_sha256'], 'prefix': prefix,
                       'encoded_size': integer(frame['encoded_bytes'], max(1, prefix), CAPACITY[layout], 'encoded bytes'),
                       'capture_sha256': checked_digest(frame['capture_sha256']),
                       'keyframe': keyframe})
    require(not watch or mode != 'none', 'the upload watch requires a P8 trace mode')
    if mode != 'none':
        require((persona, stream, layout, len(frames)) == (8, 0, 'pcm1080', 1) and
                frames[0]['input_sha256'] == P8_PACKET and frames[0]['input'].stat().st_size == 1945 and
                frames[0]['prefix'] == 64, 'P8 trace mode requires the fixed sequence-zero AU and 64-byte output oracle')
    return persona, generation, stream, layout, frames


def log_tool(argv, log, timeout):
    with log.open('xb') as target:
        process = subprocess.run(argv, stdout=target, stderr=subprocess.STDOUT, timeout=timeout)
    return process.returncode, log.read_text(errors='replace')


def expect_tool(argv, log, timeout, marker):
    status, report = log_tool(argv, log, timeout)
    require(status == 0 and marker in report.splitlines(), f'tool did not confirm {marker}. See {log}')
    return report


def chain_id(tool, cable, log):
    status, output = log_tool([tool], log, 30)
    require(status == 0, f'JTAG chain listing failed. See {log}')
    selected = []
    for block in re.split(r'(?m)^\s*[0-9]+\)\s+', output)[1:]:
        title, _, devices = block.partition('\n')
        if title.strip() == cable:
            selected.append(re.findall(r'(?mi)^\s+([0-9a-f]{8})\s+', devices.upper()))
    require(selected == [[BOARD_ID]],
            f'expected the exact single HawkEye JTAG silicon ID on {cable}. See {log}')


def checked_program_path(args, sof, phase):
    path, checksum = sof
    require(digest(path) == checksum, f'{phase} SOF changed since plan validation')
    chain_id(args.jtagconfig, args.cable, args.output / f'{phase}-chain.log')
    return path


def program(args, path, phase):
    command = [args.quartus_pgm, '-m', 'jtag', '-c', args.cable, '-o', f'p;{path}@1']
    log = args.output / f'{phase}-program.log'
    status, report = log_tool(command, log, 180)
    require(status == 0 and all(item in report for item in
                                (f'JTAG ID code 0x{BOARD_ID}', 'Configuration succeeded', 'Successfully performed operation(s)')),
            f'{phase} SRAM programming unverified. See {log}')


def stage_packets(output, asset):
    _, _, _, layout, frames = asset
    rows = []
    for item in frames:
        sequence = item['sequence']
        packet = output / f'input-{sequence}.bin'
        shutil.copyfile(item['input'], packet)
        require(digest(packet) == item['input_sha256'], f'input packet {sequence} changed while staging')
        capture = output / f'capture-{sequence}.bin'
        rows.append((sequence, item['pts'], item['dts'], item['random_access'], packet, capture, layout,
                     item['prefix'], item['encoded_size'], item['capture_sha256'],
                     '' if item['keyframe'] is None else item['keyframe']))
    table = output / 'replay.tsv'
    table.write_text(''.join('\t'.join(map(str, row))+'\n' for row in rows))
    return table


def stp(args, mode, *values):
    return [args.quartus_stp, '-t', str(HERE/'board_replay.tcl'), mode, args.cable, args.device, *map(str, values)]


def verify_captures(output, frames):
    evidence = []
    for item in frames:
        sequence = item['sequence']
        capture = output / f'capture-{sequence}.bin'
        size = capture.stat().st_size
        checksum = digest(capture)
        require(size == (item['prefix'] or item['encoded_size']) and checksum == item['capture_sha256'],
                f'capture verification failed at sequence {sequence}')
        evidence.append({'sequence': sequence, 'bytes': size, 'sha256': checksum})
    return evidence


def run(args, asset, candidate, restore):
    persona, generation, stream, layout, frames = asset
    plan = {'cable': args.cable, 'device': args.device, 'jtag_id': BOARD_ID, 'persona_id': persona,
            'generation': generation, 'stream': stream, 'layout': layout, 'frame_count': len(frames),
            'fixture_sha256': args.manifest_sha256, 'candidate_sof_sha256': candidate[1] if candidate else None,
            'restore_sof_sha256': restore[1] if restore else None, 'p8_trace_mode': args.p8_trace,
            'p8_watch': args.p8_watch, 'clock_and_pcie_host_configuration_managed_by_operator': True}
    if not args.execute:
        return plan | {'executed': False}

    # Open the existing operator-provided lock inode with no truncation.
    with args.bench_lock.open('rb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        args.output.mkdir()
        table = stage_packets(args.output, asset)
        except_replay = None
        except_restore = None
        restore_verified = None
        program_attempted = False
        captures = []
        try:
            expect_tool(stp(args, 'chain'), args.output/'chain.log', 30, 'HAWKEYE_BOARD_CHAIN_PASS')
            if candidate:
                path = checked_program_path(args, candidate, 'candidate')
                program_attempted = True
                program(args, path, 'candidate')
            expect_tool(stp(args, 'replay', persona, generation, stream, args.p8_trace, int(args.p8_watch), table),
                        args.output/'replay.log', args.timeout, f'HAWKEYE_BOARD_REPLAY_PASS {len(frames)}')
            captures = verify_captures(args.output, frames)
        except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as error:
            except_replay = str(error) or type(error).__name__
        finally:
            if restore and program_attempted:
                try:
                    path = checked_program_path(args, restore, 'restore')
                    program(args, path, 'restore')
                    expect_tool(stp(args, 'restore-native'), args.output/'restore-link.log', 45, 'HAWKEYE_BOARD_RESTORE_PASS')
                    restore_verified = True
                except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as error:
                    restore_verified = False
                    except_restore = str(error) or type(error).__name__
            receipt = plan | {'executed': True, 'replay_error': except_replay, 'restoration_error': except_restore,
                              'program_attempted': program_attempted, 'native_link_restored': restore_verified,
                              'matched_captures': captures}
            (args.output/'receipt.json').write_text(json.dumps(receipt, indent=2)+'\n')
    require(except_replay is None and except_restore is None, f'board replay or restoration failed. See {args.output / "receipt.json"}')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path, help='new evidence directory')
    parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--cable', required=True, help='exact cable listed by Quartus')
    parser.add_argument('--device', required=True, help='exact single FPGA name returned by Quartus for the cable')
    parser.add_argument('--bench-lock', required=True, type=Path, help='existing shared board/cable lock')
    parser.add_argument('--program', nargs=2, metavar=('SOF', 'SHA256'), help='volatile candidate image')
    parser.add_argument('--restore', nargs=2, metavar=('SOF', 'SHA256'), help='matching native PCIe restore image')
    parser.add_argument('--p8-trace', choices=('none', 'first-au', 'first-invalid'), default='none')
    parser.add_argument('--p8-watch', action='store_true')
    parser.add_argument('--quartus-stp', default='quartus_stp')
    parser.add_argument('--quartus-pgm', default='quartus_pgm')
    parser.add_argument('--jtagconfig', default='jtagconfig')
    parser.add_argument('--timeout', type=int, default=1800, help='replay timeout in seconds')
    parser.add_argument('--execute', action='store_true', help='perform the validated plan on the selected board')
    args = parser.parse_args()
    try:
        require(bool(args.program) == bool(args.restore), 'programming requires both candidate and restore images')
        require('10AX048' in args.device and args.cable and args.timeout > 0, 'invalid target or timeout')
        if args.execute:
            require(args.bench_lock.is_file(), 'provide the existing shared bench lock file')
        output = args.output.resolve()
        require(not output.exists() and output.parent.is_dir() and not any(char in str(output) for char in '\t\n\r'),
                'output must be a fresh directory with an existing parent and a TSV-safe path')
        args.output = output
        candidate, restore = image(args.program), image(args.restore)
        fixtures = fixture(args.manifest, args.manifest_sha256, args.p8_trace, args.p8_watch)
        print(json.dumps(run(args, fixtures, candidate, restore), indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f'{parser.prog}: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
