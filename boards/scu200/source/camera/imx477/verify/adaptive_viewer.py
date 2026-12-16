"""Pace a matched AV1 archive and adaptive RTL stream through the dual viewer.

Use a hand sweep with a pinned AV1 baseline. Ticks are synthesized at
30 Hz. The measured interval starts at delivery to the monitor, excluding
hardware and DMA, and ends when the JPEG panel is ready.
"""
import argparse
import csv
import json
from pathlib import Path
from time import monotonic_ns, sleep
from types import SimpleNamespace

from motion_compare import FPS, file_hash, inspect_stream, load, packets, require
from compare_prototype import ARCHIVE, replay
from cam8 import PROFILE_ADAPTIVE, RAW_BYTES, TICKS
from dual_monitor import run
from dual_monitor_view import panel

BURST = Path(__file__).resolve().parents[1]/'ports/dual/burst'


def verify(take, av1, example):
    base = load(BURST/'replay.json')['clips'][take.name]
    rtl = load(take/'timed/verified.json')
    raw = take/'reference.i420'
    av2 = take/'timed/stream.ivf'
    n = rtl['frames']
    model, new = replay(take/'adaptive', load(ARCHIVE/'replay.json')['clips'][take.name])
    require(rtl['timed'] and model['adaptive'] and model['ivf_sha256'] == rtl['ivf_sha256']
            and model['decoded_visible_sha256'] == rtl['decoded_visible_sha256']
            and file_hash(raw) == base['reference_sha256'] == rtl['reference_sha256']
            and file_hash(av1) == base['av1']['ivf_sha256']
            and file_hash(av2) == rtl['ivf_sha256'], 'Different input or coded sequence')
    with (BURST/'frames.csv').open() as f:
        old = [r for r in csv.DictReader(f) if r['take'] == take.name]
    vmaf = new[2]
    require(len(vmaf) == len(old) == n and all(int(r['index']) == i for i, r in enumerate(old)),
            'Incomplete score traces')
    streams = ((av1, 'AV01'), (av2, 'AV02'))
    traces = [inspect_stream(p, codec, n) for p, codec in streams]
    require(traces[1][1] == rtl['key_indices'], 'Unexpected RTL refreshes')
    paired = []
    times = []

    def source():
        with raw.open('rb') as data:
            seq = (packets(p, codec, n) for p, codec in streams)
            start = monotonic_ns()
            for i, encoded in enumerate(zip(*seq, strict=True)):
                picture = data.read(RAW_BYTES)
                ticks = i*TICKS//FPS
                streams_in = [SimpleNamespace(key=i in trace[1], packet=p, sensor_id=i, ticks=ticks)
                              for p, trace in zip(encoded, traces, strict=True)]
                sleep(max(0, start + i*10**9//FPS - monotonic_ns())*1e-9)
                times.append(monotonic_ns())
                yield SimpleNamespace(av1=streams_in[0], av2=streams_in[1], raw=picture,
                                      sensor_id=i, ticks=ticks, completed_ns=times[-1],
                                      profile=PROFILE_ADAPTIVE)

    def compare(i, left, right):
        require(abs(left-float(old[i]['av1_vmaf'])) < 1e-5
                and abs(right-vmaf[i]) < 1e-5, f'Changed score at {i}')
        paired.append(i)

    def render(left, right, **values):
        jpg = panel(left, right, **values)
        if values.get('status') == 'FINAL' and example:
            example.write_bytes(jpg)

    stats = run(source(), render, on_score=compare)
    stats['delivered_fps'] = (n-1)*1e9/(times[-1]-times[0])
    stats['elapsed_including_drain_s'] = (monotonic_ns()-times[0])*1e-9
    require(stats['frames'] == n and not stats['score_error'] and
            stats['scored_frames'] == len(paired) > 0 and paired == sorted(set(paired))
            and paired[-1] == n-1, 'Incomplete replay')
    for name, (sizes, keys) in zip(('av1', 'av2'), traces):
        require((stats[name]['native_bytes'], stats[name]['keys']) ==
                (sum(sizes), len(keys)), 'Bad packet accounting')
    stats['delivery_to_jpeg_ms'] = stats.pop('dma_to_display_submit_ms')
    stats['nominal_fps'] = stats.pop('sensor_fps')
    stats.update(source='Host replay at nominal 30 Hz with synthetic IDs and ticks',
                 av1_source=base['av1_source'], av2_source='Verilator', take=take.name)
    return stats


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('take', type=Path)
    p.add_argument('av1', type=Path)
    p.add_argument('--example', type=Path)
    args = p.parse_args()
    print(json.dumps(verify(args.take, args.av1, args.example), indent=2, allow_nan=False))
