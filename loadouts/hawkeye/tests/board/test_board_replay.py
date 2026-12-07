#!/usr/bin/env python3
"""No-board integration checks for the exact CLI, Tcl scan and volatile restore plan."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from run_board_replay import HERE, P8_PACKET


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tool(path, body):
    path.write_text(f'#!{sys.executable}\n{body}\n')
    path.chmod(0o755)
    return str(path)


def run(case, p8_fixture=None):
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
        persona = 8 if fixed else 2
        packet = p8_fixture.read_bytes() if fixed else b'\x00\x00\x01\x46\x01\xab'
        if fixed:
            assert digest(packet) == P8_PACKET
        expected_input = work/'expected-input.bin'
        expected_input.write_bytes(packet)
        frame = {'input': expected_input.name, 'input_sha256': digest(packet), 'capture_sha256': digest(b'B'*64),
                 'encoded_bytes': 3149811 if fixed else 64, 'pts': 0, 'dts': 0, 'random_access': 1}
        if fixed:
            frame['capture_prefix'] = 64
        manifest = work/'fixture.json'
        manifest.write_text(json.dumps({'persona_id': persona, 'generation': 1, 'layout': 'pcm1080' if fixed else 'av1',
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
        if fixed and case in ('pass', 'frame-error'):
            transcript = (output/'replay.log').read_text()
            assert transcript.count('P8_FIRST_AU_UPLOAD_WATCH words=') == 17 and 'words=487 cursor=1948' in transcript
            assert transcript.count('P8_FIRST_AU 0 ') == 96 and transcript.count('P8_FIRST_INVALID_RAW 0 21 ') == 6
            assert '\nP8_FIRST_AU_EXPECTED_TAG 1 5 0\nP8_FIRST_AU_DUMP_PASS\n' in transcript
        print('TEST_PASS', case, 'p8' if fixed else 'base')


def run_bar0(case, layout):
    with TemporaryDirectory(prefix='hawkeye-bar0-mock-') as name:
        work = Path(name)
        lock, resource = work/'board.lock', work/'resource0'
        lock.touch()
        resource.touch()
        persona = 2 if layout == 'av1' else 3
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
    assert sys.argv[10:] == (['3', '64', '1'] if mode == 'frame-pcm1440' else [])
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


if __name__ == '__main__':
    for scenario in ('pass', 'direct', 'frame-error', 'stale', 'bad-output', 'wrong-chain', 'restore-down', 'missing-marker'):
        run(scenario)
    if len(sys.argv) > 1:
        first_packet = Path(sys.argv[1]).resolve(strict=True)
    else:
        first_packet = HERE.parent/'p8-first-au/fixture/first-au.hevc'
    if first_packet.is_file():
        run('pass', first_packet)
        run('frame-error', first_packet)
    for scenario, layout in (('pass', 'av1'), ('pass', 'pcm1440'), ('wrong-persona', 'av1'), ('bad-output', 'pcm1440')):
        run_bar0(scenario, layout)
