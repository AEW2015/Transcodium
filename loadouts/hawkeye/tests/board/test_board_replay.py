#!/usr/bin/env python3
"""No-board integration checks for the exact CLI, Tcl scan and volatile restore plan."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from run_board_replay import HERE, P8_PACKET, fixture


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tool(path, body):
    path.write_text(f'#!{sys.executable}\n{body}\n')
    path.chmod(0o755)
    return str(path)


def run(case, p8_fixture=None, *, geometry=False):
    with TemporaryDirectory(prefix='hawkeye-board-mock-') as name:
        work = Path(name)
        cable, device = 'Mock cable [1-9]', '@1: 10AX048 (mock)'
        lock = work/'board.lock'
        lock.touch()
        events = work/'events.txt'
        candidate, restore = work/'candidate.sof', work/'restore.sof'
        candidate.write_bytes(b'test image bytes')
        restore.write_bytes(b'test restore bytes')
        fixed = p8_fixture is not None
        persona = 8 if fixed else 10 if geometry else 2
        packet = p8_fixture.read_bytes() if fixed else b'\x00\x00\x01\x46\x01\xab'
        if geometry:
            packet = packet.ljust(65535, b'B')
        if fixed:
            assert digest(packet) == P8_PACKET
        expected_input = work/'expected-input.bin'
        expected_input.write_bytes(packet)
        frame = {'input': expected_input.name, 'input_sha256': digest(packet), 'capture_sha256': digest(b'B'*64),
                 'encoded_bytes': 3149811 if fixed else 64, 'pts': 0, 'dts': 0, 'random_access': 1}
        if fixed:
            frame['capture_prefix'] = 64
        if geometry:
            frame['keyframe'] = 1
        manifest = work/'fixture.json'
        layout = 'pcm1080' if fixed else 'av1-1440p' if geometry else 'av1'
        manifest.write_text(json.dumps({'persona_id': persona, 'generation': 1, 'layout': layout,
                                        'frames': [frame]}))
        script = tool(work/'quartus_stp', '''import os, subprocess, sys
assert sys.argv[1] == '-t'
with open(os.environ['MOCK_EVENTS'], 'a') as output:
    output.write(sys.argv[3] + '\\n')
if sys.argv[3] == 'replay' and os.environ['MOCK_SCENARIO'] == 'missing-marker':
    sys.exit(0)
sys.exit(subprocess.run(['tclsh', os.environ['MOCK_TCL'], *sys.argv[2:]]).returncode)''')
        pgm = tool(work/'quartus_pgm', '''import os, sys
from pathlib import Path
assert sys.argv[1:5] == ['-m', 'jtag', '-c', 'Mock cable [1-9]']
with open(os.environ['MOCK_EVENTS'], 'a') as output:
    output.write(Path(sys.argv[-1].removeprefix('p;').removesuffix('@1')).name + '\\n')
print('JTAG ID code 0x02E240DD\\nConfiguration succeeded\\nSuccessfully performed operation(s)')''')
        jtagconfig = tool(work/'jtagconfig', '''import os
print('1) Mock cable [1-9]')
print('  12345678 unexpected' if os.environ['MOCK_SCENARIO'] == 'wrong-chain' else '  02E240DD 10AX048')''')
        env = {**os.environ, 'MOCK_SCENARIO': case, 'MOCK_EVENTS': str(events), 'MOCK_TCL': str(HERE/'mock_jtag.tcl'),
               'MOCK_DEVICE': device, 'MOCK_EXPECTED_INPUT': str(expected_input), 'MOCK_PERSONA': str(persona)}
        output = work/'evidence'
        argv = [sys.executable, '-B', str(HERE/'run_board_replay.py'), str(manifest), str(output),
                '--manifest-sha256', digest(manifest.read_bytes()), '--cable', cable, '--device', device,
                '--bench-lock', str(lock), '--quartus-stp', script, '--quartus-pgm', pgm, '--jtagconfig', jtagconfig]
        if case != 'direct':
            argv += ['--program', str(candidate), digest(candidate.read_bytes()), '--restore', str(restore), digest(restore.read_bytes())]
        if fixed:
            argv += ['--p8-trace', 'first-invalid', '--p8-watch']
        dry = subprocess.run(argv, env=env, capture_output=True, text=True, check=True)
        assert not output.exists() and not events.exists() and json.loads(dry.stdout)['executed'] is False
        attempted = subprocess.run([*argv, '--execute'], env=env, capture_output=True, text=True)
        receipt = json.loads((output/'receipt.json').read_text())
        checks = events.read_text().splitlines()
        if case == 'direct':
            assert checks == ['chain', 'replay'] and receipt['native_link_restored'] is None
        elif case == 'wrong-chain':
            assert checks == ['chain'] and receipt['native_link_restored'] is None and not receipt['program_attempted']
        else:
            assert checks == ['chain', 'candidate.sof', 'replay', 'restore.sof', 'restore-native'], checks
            assert receipt['native_link_restored'] is (case != 'restore-down')
        if case in ('pass', 'direct'):
            assert attempted.returncode == 0 and receipt['matched_captures'][0]['sha256'] == digest(b'B'*64)
        else:
            assert attempted.returncode == 1, (attempted.stderr, receipt)
        if geometry and case in ('oversize-output', 'bad-keyframe'):
            transcript = (output/'replay.log').read_text()
            error = 'Invalid encoded size 65537' if case == 'oversize-output' else 'Fenced size or keyframe differs'
            assert 'MOCK_LEASE_RELEASED' in transcript and error in transcript
            assert 'Read an unqualified output lease' not in transcript and not (output/'capture-0.bin').exists()
        if fixed and case in ('pass', 'frame-error'):
            transcript = (output/'replay.log').read_text()
            assert transcript.count('P8_FIRST_AU_UPLOAD_WATCH words=') == 17 and 'words=487 cursor=1948' in transcript
            assert transcript.count('P8_FIRST_AU 0 ') == 96 and transcript.count('P8_FIRST_INVALID_RAW 0 21 ') == 6
            assert '\nP8_FIRST_AU_EXPECTED_TAG 1 5 0\nP8_FIRST_AU_DUMP_PASS\n' in transcript
        if fixed and case in ('p8-upload-invalid', 'p8-upload-reject'):
            path = output/'replay.log'
            transcript = path.read_text()
            assert transcript.count('P8_FIRST_INVALID_UPLOAD_RAW 0 21 ') == 6
            assert transcript.count('P8_FIRST_INVALID_UPLOAD_PASS words=2 cursor=8 flags=0x20000002') == 1
            assert ('P8_FIRST_AU_DUMP_PASS' in transcript) is (case == 'p8-upload-invalid')
            if case == 'p8-upload-reject':
                assert 'HAWKEYE_JTAG_UPLOAD_FAILED byte=8' in transcript
            result = subprocess.check_output([sys.executable, '-B', str(HERE.parent/'p8-first-au/compare.py'),
                                              str(path), '--upload-tag', '1', '5', '0'], text=True)
            assert json.loads(result)['first_invalid']['observed_keep'] == 0xf0
        if fixed and case == 'p8-wrong-schema':
            transcript = (output/'replay.log').read_text()
            assert 'Unexpected P8 first-invalid schema' in transcript
            assert 'P8_FIRST_AU_UPLOAD_WATCH' not in transcript
        print('TEST_PASS', case, layout, 'jtag')


def run_bar0(case, layout):
    with TemporaryDirectory(prefix='hawkeye-bar0-mock-') as name:
        work = Path(name)
        lock, resource = work/'board.lock', work/'resource0'
        lock.touch()
        resource.touch()
        persona = {'av1': 2, 'pcm1440': 3, 'av1-1440p': 10}[layout]
        packet = work/'input.bin'
        packet.write_bytes(b'\x01\x02\x03\x04')
        frame = {'input': packet.name, 'input_sha256': digest(packet.read_bytes()), 'capture_sha256': digest(b'B'*64),
                 'encoded_bytes': 64, 'pts': 5, 'dts': 3, 'random_access': 1, 'keyframe': 1}
        manifest = work/'fixture.json'
        manifest.write_text(json.dumps({'persona_id': persona, 'generation': 1, 'layout': layout, 'frames': [frame]}))
        binary = tool(work/'hawkeye-bar-replay', '''import fcntl, os, sys
from pathlib import Path
with open(os.environ['MOCK_LOCK'], 'rb') as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        pass
    else:
        raise RuntimeError('BAR0 tool launched without the shared lock')
mode = sys.argv[2]
case = os.environ['MOCK_SCENARIO']
persona = int(os.environ['MOCK_PERSONA'])
if mode == 'info':
    print(f'generation=1 persona={persona if case != "wrong-persona" else 9} control=0x92')
else:
    assert sys.argv[3:8] == ['0', '0', '5', '3', '1']
    assert Path(sys.argv[8]).read_bytes() == bytes((1, 2, 3, 4))
    expected_mode = {2: 'frame', 3: 'frame-pcm1440', 10: 'frame-av1-1440p'}[persona]
    assert mode == expected_mode and sys.argv[10:] == {2: [], 3: ['3', '64', '1'], 10: ['64', '1']}[persona]
    Path(sys.argv[9]).write_bytes((b'X' if case == 'bad-output' else b'B')*64)
    print('stream=0 sequence=0 generation=1 bytes=64 keyframe=1 upload_and_stage_ns=10 '
          'submit_to_fenced_status_ns=20 fetch_and_release_ns=30')''')
        output = work/'evidence'
        env = {**os.environ, 'MOCK_LOCK': str(lock), 'MOCK_SCENARIO': case, 'MOCK_PERSONA': str(persona)}
        argv = [sys.executable, '-B', str(HERE/'replay_bar0.py'), str(manifest), str(output),
                '--manifest-sha256', digest(manifest.read_bytes()), '--bench-lock', str(lock), '--resource0', str(resource),
                '--replay-binary', binary, '--replay-sha256', digest(Path(binary).read_bytes())]
        dry = subprocess.run(argv, env=env, capture_output=True, text=True, check=True)
        assert not output.exists() and json.loads(dry.stdout)['executed'] is False
        actual = subprocess.run([*argv, '--execute'], env=env, capture_output=True, text=True)
        receipt = json.loads((output/'receipt.json').read_text())
        if case == 'pass':
            assert actual.returncode == 0 and receipt['matched_captures'][0]['fetch_and_release_ns'] == 30
        else:
            assert actual.returncode == 1 and not receipt['matched_captures']
        print('TEST_PASS', case, layout, 'bar0')


def check_descriptor_windows():
    with TemporaryDirectory(prefix='hawkeye-descriptors-') as name:
        work = Path(name)
        binary = work/'hawkeye-bar-replay'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        str(HERE.parents[1]/'hawkeye_bar_replay.c'), '-o', str(binary)], check=True)
        exact = subprocess.check_output([str(binary), 'layout-av1-1440p', '65536'], text=True)
        words = [int(word, 16) for word in exact.splitlines()]
        assert len(words) == 16
        packed = sum(word << (32 * index) for index, word in enumerate(words))
        assert (packed >> 130) & 0xffffffff == 65536
        assert (packed >> 162) & 0xffffffff == 65536
        assert (packed >> 194) & 0xffffffffffffffff == 0xb40000
        assert (packed >> 258) & 0xffffffffffffffff == 0
        assert (packed >> 354) & 0xffffffff == 0
        for value in ('0', '-1', '65537', '18446744073709551615'):
            result = subprocess.run([str(binary), 'layout-av1-1440p', value], capture_output=True, text=True)
            assert result.returncode != 0 and not result.stdout
        resource = work/'no-device'
        result = subprocess.run([str(binary), str(resource), 'frame-av1-1440p', '1', '0', '0', '0', '1',
                                 'input', 'output', '64', '1'], capture_output=True, text=True)
        assert result.returncode != 0 and 'numeric argument' in result.stderr
        assert not resource.exists()

        script = work/'compare.tcl'
        script.write_text('''source [lindex $argv 0]
set descriptor [hawkeye_jtag::descriptor 0 2 9000 8995 1 1 0 65536 av1-1440p]
for {set i 0} {$i < 16} {incr i} {
    puts [format %08x [hawkeye_jtag::field $descriptor [expr {32*$i}] 32]]
}
foreach {stream bytes} {1 65536 0 65537 0 0} {
    if {![catch {hawkeye_jtag::descriptor $stream 2 9000 8995 1 1 0 $bytes av1-1440p}]} {
        error "Unexpected acceptance of an out-of-range descriptor"
    }
}
''')
        assert subprocess.check_output(['tclsh', str(script), str(HERE/'hawkeye_jtag_replay.tcl')], text=True) == exact
        print('TEST_PASS persona 10 C and Tcl descriptors, exact-fit and oversize')


def check_manifest_windows():
    with TemporaryDirectory(prefix='hawkeye-geometry-') as name:
        work = Path(name)
        packet = work/'input.bin'
        manifest = work/'fixture.json'
        reference = {'input': packet.name, 'capture_sha256': digest(b'O'), 'encoded_bytes': 65536,
                     'pts': 0, 'dts': 0, 'random_access': 1, 'keyframe': 1}
        complete = {'persona_id': 10, 'generation': 1, 'layout': 'av1-1440p', 'output_size': [2560, 1440]}
        cases = ((65536, {}, {}, None), (65537, {}, {}, 'padded input'),
                 (65536, {}, {'encoded_bytes': 65537}, 'encoded bytes'),
                 (65536, {'stream': 1}, {}, 'stream zero'),
                 (65536, {'output_size': [3840, 2160]}, {}, 'output fixture'),
                 (65536, {'layout': 'av1'}, {}, 'persona 10 requires'),
                 (65536, {'persona_id': 2}, {}, 'persona 10 requires'))
        for length, profile_changes, frame_changes, error in cases:
            data = b'I' * length
            packet.write_bytes(data)
            frame = reference | {'input_sha256': digest(data)} | frame_changes
            raw_manifest = json.dumps(complete | profile_changes | {'frames': [frame]}).encode()
            manifest.write_bytes(raw_manifest)
            try:
                fixture(manifest, digest(raw_manifest), 'none', False)
            except ValueError as observed:
                assert error is not None and error in str(observed)
            else:
                assert error is None
        print('TEST_PASS persona 10 manifest stream, geometry, ingress and egress bounds')


if __name__ == '__main__':
    check_descriptor_windows()
    check_manifest_windows()
    for scenario in ('pass', 'direct', 'frame-error', 'stale', 'bad-output', 'wrong-chain', 'restore-down', 'missing-marker'):
        run(scenario)
    run('direct', geometry=True)
    run('oversize-output', geometry=True)
    run('bad-keyframe', geometry=True)
    if len(sys.argv) > 1:
        first_packet = Path(sys.argv[1]).resolve(strict=True)
    else:
        first_packet = HERE.parent/'p8-first-au/fixture/first-au.hevc'
    if first_packet.is_file():
        run('pass', first_packet)
        run('frame-error', first_packet)
        run('p8-upload-invalid', first_packet)
        run('p8-upload-reject', first_packet)
        run('p8-wrong-schema', first_packet)
    for scenario, layout in (('pass', 'av1'), ('pass', 'pcm1440'), ('pass', 'av1-1440p'),
                             ('wrong-persona', 'av1'), ('bad-output', 'pcm1440')):
        run_bar0(scenario, layout)
