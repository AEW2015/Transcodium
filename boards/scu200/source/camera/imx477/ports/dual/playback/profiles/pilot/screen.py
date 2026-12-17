#!/usr/bin/env python3
"""Screen archived Drone 2/3 hardware flights and Drone 3 dual RTL controls.

Run in the camera Python environment. The CSV separates measurements, two
offline screens and independent 30-picture simulation windows. All byte
comparisons include native headers, except the two RTL guard thresholds.
"""
import argparse
import csv
from pathlib import Path
from statistics import correlation, fmean, median
import sys

HW = Path(__file__).resolve().parents[2] / 'hw'
sys.path[:0] = [str(HW), str(HW/'tests')]
from compare import INFO, MANIFEST, TICKS, check, load, pct, recording
from drone_profiles import FIXED, TUNED
from event_pilot import verify_control

FPS = 30
SCALE = FPS * 8
LINK = 25_000_000
MS = 1000 / TICKS


def flight(study, clip):
    old, a = recording(study/'hardware-v2/flights'/clip, clip, TUNED)
    new, b = recording(study/'hardware-v3/flights'/clip, clip, FIXED)
    for field in ('model', 'vmaf_version', 'decoder_sha256', 'color'):
        check(a['AV02'][field] == b['AV02'][field], f'{clip} changed {field}')
    v = new['AV02']
    # Each flight starts empty. In the ideal link model one entire access
    # unit arrives every 1/30 s. Ignore headers outside the codec, FEC, loss
    # and retransmission. Scale all byte counts by 8*FPS for exact arithmetic.
    debt = limited = 0
    for i, (d2, av1, av2) in enumerate(zip(old['AV02'], new['AV01'], v, strict=True)):
        check(d2['raw_sha256'] == av2['raw_sha256'], f'{clip} input mismatch at {i}')
        check(0 < av2['tile_bytes'] <= av2['packet_bytes'], f'{clip} tile size at {i}')
        # Retrospective screen on the recorded K P K -> proposed P schedule.
        # The decision uses the three prior tiles only. The thresholds were
        # explored on these flights. Restricting the comparison to Drone 2
        # keys adds selection bias. Both encoders' histories and settings
        # differ. Changing a decision changes future references and schedules.
        # The matched byte gap is descriptive, never a predicted saving.
        flag = False
        if i >= 3 and not av2['key']:
            k, p, k2 = v[i-3:i]
            flag = (k['key'] and not p['key'] and k2['key'] and
                    p['tile_bytes'] >= 48*1024 and 4*p['tile_bytes'] > 5*k['tile_bytes'])
        size = av2['packet_bytes'] * SCALE
        wait_ms = debt * 1000 / (LINK * FPS)
        debt = max(0, debt + size - LINK)
        # Separate ideal governor. Cap the next pre-service wait at one
        # picture. Excess is a re-encoding target. Never truncate a packet.
        excess = max(0, limited + size - 2*LINK)
        limited = max(0, limited + size - excess - LINK)
        yield av1, av2, d2, flag, wait_ms, excess


def summarize(rows):
    one, two, _, _, wait, excess = zip(*rows)
    a, b = ([x['last_cycles'] * MS for x in stream] for stream in (one, two))
    sizes = [x['packet_bytes'] for x in two]
    n = len(rows)
    yield 'hardware', dict(
        av1_mbps=fmean(x['packet_bytes'] for x in one)*SCALE/1e6,
        av2_mbps=fmean(sizes)*SCALE/1e6,
        av2_header_mbps=fmean(x['packet_bytes']-x['tile_bytes'] for x in two)*SCALE/1e6,
        av2_larger_than_av1=sum(y['packet_bytes'] > x['packet_bytes'] for x, y in zip(one, two)),
        av1_last_p95_ms=pct(a, .95), av2_last_p95_ms=pct(b, .95),
        last_byte_pearson_r=correlation(a, b),
        av1_finishes_later=sum(x > y for x, y in zip(a, b)),
        av2_lag_max_ms=max(max(0, y-x) for x, y in zip(a, b)))
    flagged = [(x, y, z) for x, y, z, flag, *_ in rows if flag]
    keys = [(y, z) for x, y, z in flagged if z['key']]
    gap = sum(y['packet_bytes']-z['packet_bytes'] for y, z in keys)
    yield 'guard_screen', dict(
        flagged_inters=len(flagged),
        flagged_larger_than_av1=sum(y['packet_bytes'] > x['packet_bytes'] for x, y, z in flagged),
        matched_d2_keys=len(keys),
        matched_larger_than_d2=sum(y['packet_bytes'] > z['packet_bytes'] for y, z in keys),
        matched_d3_minus_d2_bytes=gap, gap_over_run_mbps=gap*SCALE/(n*1e6),
        matched_d3_minus_d2_vmaf=fmean(y['vmaf']-z['vmaf'] for y, z in keys) if keys else '')
    affected = [i for i, e in enumerate(excess) if e]
    cut = sum(excess) / SCALE
    yield 'ideal_fifo_25Mbps', dict(
        unshaped_peak_wait_ms=max(wait), waits_over_one_period=sum(t > 1000/FPS for t in wait),
        affected_frames=len(affected), affected_keys=sum(two[i]['key'] for i in affected),
        target_reduction_bytes=cut, target_pct_of_all_bytes=100*cut/sum(sizes),
        target_pct_of_affected_bytes=100*cut/sum(sizes[i] for i in affected) if affected else '',
        max_target_pct_per_frame=max(100*e/(SCALE*s) for e, s in zip(excess, sizes)))


def control(folder):
    capture = load(folder/'capture.json')
    check(verify_control(folder, capture) == FIXED and capture['count'] == 30, str(folder))
    with (folder/'timings.csv').open() as f:
        return [{k: int(v) for k, v in row.items()} for row in csv.DictReader(f)]


def simulation(rows):
    # Readiness stalls may overlap other work. These are not time savings.
    delay = [(r['av2_first_payload']-r['av2_first_byte'])*MS for r in rows]
    yield 'rtl_simulation', dict(
        frames_with_av1_stalls=sum(r['av1_stalls'] > 0 for r in rows),
        frames_with_av2_stalls=sum(r['av2_stalls'] > 0 for r in rows),
        mean_av1_stall_ms=fmean(r['av1_stalls'] for r in rows)*MS,
        mean_av2_stall_ms=fmean(r['av2_stalls'] for r in rows)*MS,
        mean_last_planar_ms=fmean(r['last_planar'] for r in rows)*MS,
        mean_av2_last_ms=fmean(r['av2_last_byte'] for r in rows)*MS,
        av2_first_byte_to_payload_median_ms=median(delay),
        av2_first_byte_to_payload_p95_ms=pct(delay, .95),
        av2_first_byte_to_payload_max_ms=max(delay))


def export(study, output, controls):
    # A reproduced simulation may still be in drone2_bench.py's candidate subfolder.
    if (controls/'candidate').is_dir():
        controls = controls/'candidate'
    flights = {name: list(flight(study, name)) for name in INFO}
    sims = {name: control(controls/name) for name, test in MANIFEST['tests'].items()
            if not test.get('hardware_only')}
    with output.open('x', newline='') as f:
        writer = csv.writer(f, lineterminator='\n')
        writer.writerow(['source', 'scene', 'frames', 'metric', 'value'])
        for group, report in ((flights, summarize), (sims, simulation)):
            group['all'] = [row for scene in group.values() for row in scene]
            for scene, rows in group.items():
                for source, fields in report(rows):
                    for k, v in fields.items():
                        writer.writerow([source, scene, len(rows), k,
                                         round(v, 6) if isinstance(v, float) else v])


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('study', type=Path, help='ddr-playback directory containing hardware-v2 and hardware-v3')
    p.add_argument('output', type=Path, help='new CSV file')
    p.add_argument('--controls', type=Path, help='defaults to STUDY/hardware-v3/controls')
    args = p.parse_args()
    export(args.study, args.output, args.controls or args.study/'hardware-v3/controls')
