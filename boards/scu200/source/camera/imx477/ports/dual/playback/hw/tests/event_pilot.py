"""Map a verified AV1 Event and AV2 Pilot simulation to its fixed replay ID."""
import csv
from hashlib import sha256
import json
import re

from drone_profiles import FIXED, PROFILES
from record import CODECS, PERIOD, TICKS, require


TRACE = re.compile(r'profile frame=(\d+) requested=([PE]{2}) applied=([PE]{2}) first_word=(\d+)')


def verify_modes(log, timings, count):
    """Verify the two worker inputs on every simulated picture, including inters."""
    traces = [line for line in log.splitlines() if line.startswith('profile ')]
    require(len(traces) == len(timings) == count and count > 0 and
            f'PLAYBACK_PASS frames={count} ' in log, 'Incomplete independent mode trace')
    for i, (line, clock) in enumerate(zip(traces, timings, strict=True)):
        match = TRACE.fullmatch(line)
        require(match and int(match[1]) == i == int(clock['frame']) and
                match[2] == match[3] == 'EP' and int(match[4]) == int(clock['first_planar'])
                and int(clock['period']) == PERIOD and
                int(match[4]) + int(clock['pair_done']) < PERIOD,
                f'Expected AV1 Event and AV2 Pilot at frame {i}')


def verify_control(folder, capture):
    """A configurable simulation has no fixed ID. Check its trace before comparing it."""
    expected = dict(PROFILES[FIXED], profile_select='independent_av1_av2')
    require(capture['variant'] == expected and capture['source'] == 'cam8 Verilator playback simulation'
            and capture['clock_hz'] == TICKS and capture['scene'] == folder.name,
            'Need an independent AV1/AV2 profile simulation for this window')
    with (folder/'timings.csv').open() as stream:
        timings = list(csv.DictReader(stream))
    verify_modes(folder.with_suffix('.log').read_text(), timings, capture['count'])
    results = json.loads((folder/'results.json').read_text())
    require(results['simulator_sha256'] == capture['simulator_sha256']
            and results['variant'] == expected and results['count'] == capture['count']
            and results['scene'] == capture['scene'], 'Mismatched simulation results')
    for codec in CODECS:
        require(len(capture['rows'][codec]) == capture['count'] and
                sha256((folder/f'{codec}.ivf').read_bytes()).hexdigest() == results[codec]['ivf_sha256'],
                f'Invalid {codec} simulation control')
    return FIXED
