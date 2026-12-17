#!/usr/bin/env python3
"""Replay a contiguous 30 Hz clip through the dual Verilator simulator.

RAW is 1920x1088 I420, with 1080 visible rows and neutral per-plane padding.
The simulation starts with frame zero. first_request, last_read and first_planar
are frame-relative cycles. The byte, input, record, footer and completion events
are relative to first_planar. Counts and timestamps are preserved in timings.csv.
"""
import argparse
from contextlib import ExitStack
import csv
from hashlib import sha256
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

CAMERA = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(CAMERA/'host'), str(CAMERA/'verify')]
from av2_benchmark import (COLOR, FILE, FRAME, RAW_BYTES, TICKS, compare, file_hash,
                           latency, measure, require)
from av_bitrate import statistics
from cam8 import MAX_RESULT_BYTES, MIN_RESULT_BYTES, PROFILE_DETAIL, Parser
from dual_capture import CODECS, check_av2_headers

SOURCE = 'cam8 Verilator playback simulation'
PERIOD = TICKS // 30
READ_BEATS = 1920 * 1080 * 2 // 32  # packed YUYV on a 256-bit AXI bus
BURSTS = READ_BEATS // 16
FIELDS = ['frame', 'cpr8_bytes', 'first_planar', 'last_input', 'last_planar',
          'peak_words', 'av1_stalls', 'av2_stalls']
FIELDS += [f'{codec}_{field}' for codec in ('av1', 'av2')
           for field in ('first_byte', 'last_byte', 'tile_bytes')]
FIELDS += [f'{stream}_{field}' for stream in ('raw', 'av1', 'av2')
           for field in ('first_header', 'first_payload', 'first_record', 'last_header', 'last_record')]
FIELDS += ['footer_start', 'pair_done', 'period', 'read_beats', 'burst_count', 'first_request', 'last_read']
EXTRA = ['av1_key', 'av2_key', 'av1_packet_bytes', 'av2_packet_bytes']


def read_picture(pipe, parser, index):
    values = list(map(int, pipe.readline(1024).split()))
    require(len(values) == len(FIELDS), f'Missing or incomplete timing row at frame {index}')
    r = dict(zip(FIELDS, values, strict=True))
    require(min(values) >= 0 and r['frame'] == index and r['period'] == PERIOD and
            MIN_RESULT_BYTES <= r['cpr8_bytes'] <= MAX_RESULT_BYTES, f'Bad frame header at {index}')
    require((r['read_beats'], r['burst_count']) == (READ_BEATS, BURSTS),
            f'Incorrect AXI beat or burst count at {index}')
    origin = r['first_planar']
    require(0 <= r['first_request'] <= origin <= r['last_read'] <= origin+r['last_planar']
            and 0 <= r['last_input'] <= r['last_planar'] < r['footer_start']
            and r['footer_start']+7 == r['pair_done'] < PERIOD-origin,
            f'Invalid playback timing or missed deadline at {index}')
    for stream in ('raw', 'av1', 'av2'):
        first, last = r[f'{stream}_first_header'], r[f'{stream}_last_header']
        require(0 <= first <= last and r[f'{stream}_first_payload'] == first+1
                and r[f'{stream}_first_record'] == first+16
                and r[f'{stream}_last_record'] == last+16 < r['footer_start'],
                f'Invalid {stream} record timing at {index}')
    payload = pipe.read(r['cpr8_bytes'])
    require(len(payload) == r['cpr8_bytes'], f'Truncated CPR8 at {index}')
    pic = parser.parse(payload, 0)
    require(pic.profile == PROFILE_DETAIL and pic.sensor_id == index+1,
            f'Incorrect CPR8 profile or frame ID at {index}')
    for name, packet in (('av1', pic.av1), ('av2', pic.av2)):
        counters = tuple(r[f'{name}_{field}'] for field in ('first_byte', 'last_byte', 'tile_bytes'))
        require(counters == (packet.first_cycles, packet.last_cycles, packet.tile_bytes)
                and 0 <= packet.first_cycles <= packet.last_cycles <= r[f'{name}_last_record'],
                f'{name} entropy counter mismatch at {index}')
        r[f'{name}_key'] = int(packet.key)
        r[f'{name}_packet_bytes'] = len(packet.packet)
    return pic, r


def replay(sim, raw, out, count, scene):
    # Keep one parser and one simulator process for the entire prediction history.
    parser = Parser()
    rows = {codec: [] for codec in CODECS}
    timings = []
    cmd = [sim, raw, '0', str(count), '2', '1', '-']
    with ExitStack() as stack:
        ref = out/'reference.i420'
        if raw.stat().st_size == count*RAW_BYTES:
            ref.symlink_to(raw.resolve())
            prefix = None
        else:
            # The scorer requires exact EOF. Save only the selected prefix.
            prefix = stack.enter_context(ref.open('xb'))
        src = stack.enter_context(raw.open('rb'))
        csv_file = stack.enter_context((out/'timings.csv').open('x', newline=''))
        table = csv.DictWriter(csv_file, fieldnames=FIELDS+EXTRA)
        table.writeheader()
        writers = {}
        for codec in CODECS:
            stream = stack.enter_context((out/f'{codec}.ivf').open('xb'))
            stream.write(FILE.pack(b'DKIF', 0, FILE.size, codec.encode(), 1920, 1088, 30, 1, count, 0))
            writers[codec] = stream
        proc = stack.enter_context(subprocess.Popen(cmd, stdout=subprocess.PIPE))
        try:
            for i in range(count):
                pic, timing = read_picture(proc.stdout, parser, i)
                require(pic.ticks == i*PERIOD, f'Incorrect CPR8 issue timestamp at {i}')
                require(pic.raw == src.read(RAW_BYTES), f'Planar sample mismatch at {i}')
                if prefix is not None:
                    prefix.write(pic.raw)
                raw_hash = sha256(pic.raw).hexdigest()
                for codec, packet in zip(CODECS, (pic.av1, pic.av2), strict=True):
                    stream = writers[codec]
                    stream.write(FRAME.pack(len(packet.packet), i))
                    stream.write(packet.packet)
                    rows[codec].append(dict(sensor_id=pic.sensor_id, ticks=pic.ticks, key=packet.key,
                        first_cycles=packet.first_cycles, last_cycles=packet.last_cycles,
                        tile_bytes=packet.tile_bytes, packet_bytes=len(packet.packet),
                        raw_sha256=raw_hash, packet_sha256=sha256(packet.packet).hexdigest(),
                        dma_to_packet_ns=None))
                rows['AV02'][-1]['profile'] = pic.profile
                table.writerow(timing)
                timings.append(timing)
                csv_file.flush()
            require(not proc.stdout.read(1) and proc.wait() == 0, 'Unexpected output or simulator failure')
        except BaseException:
            proc.kill()
            raise
    capture = dict(format='CPR8', source=SOURCE, profile=PROFILE_DETAIL, scene=scene,
                   clock_hz=TICKS, color=COLOR, count=count, supplied_image_sha256=None,
                   simulator_sha256=file_hash(sim), rows=rows)
    (out/'capture.json').write_text(json.dumps(capture, indent=2)+'\n')
    return capture, timings


def score(out, capture, timings):
    rows = capture['rows']
    check_av2_headers(out, PROFILE_DETAIL, rows['AV02'])
    summary = {k: v for k, v in capture.items() if k != 'rows'}
    for codec, name in zip(CODECS, ('av1', 'av2'), strict=True):
        records = rows[codec]
        keys = [i for i, row in enumerate(records) if row['key']]
        folder = out/codec
        folder.mkdir()
        # Only one full-resolution scoring pair is needed on disk at a time.
        with TemporaryDirectory(dir=os.environ.get('CAM8_SCRATCH',folder)) as tmp:
            result = measure(Path(tmp), out/'reference.i420', out/f'{codec}.ivf', codec,
                             capture['count'], scene=capture['scene'], source=SOURCE, keys=keys, rows=records)
            report = Path(tmp)/'scores.json'
            values = [f['metrics']['vmaf'] for f in json.loads(report.read_text())['frames']]
            shutil.copyfile(report,folder/'scores.json')
        result.update(min_vmaf=min(values), frames_above_90=sum(v > 90 for v in values))
        if len(records) >= 30 and len(keys) < len(records):
            result['variation'], _ = statistics(([r['packet_bytes'] for r in records], set(keys)))
        result['simulated_issue_to_entropy_ms'] = {
            event: latency((r['first_planar']+r[f'{name}_{event}'])*1000/TICKS for r in timings)
            for event in ('first_byte', 'last_byte')}
        summary[codec] = result
        print(codec, len(records), 'Mbps', round(result['mbps_at_30fps'], 6),
              'VMAF', round(result['mean_vmaf'], 4), flush=True)
    summary['comparison'] = compare(summary['AV01'], summary['AV02'])
    (out/'results.json').write_text(json.dumps(summary, indent=2)+'\n')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('sim', type=Path, metavar='SIM')
    ap.add_argument('raw', type=Path, metavar='RAW')
    ap.add_argument('out', type=Path, metavar='OUT')
    ap.add_argument('--frames', type=int, help='Use a prefix, default all frames')
    ap.add_argument('--scene', required=True, help='Clip name for paired scoring')
    args = ap.parse_args()
    total, extra = divmod(args.raw.stat().st_size, RAW_BYTES)
    count = args.frames if args.frames is not None else total
    if extra or not 0 < count <= min(256, total) or not args.scene.strip():
        ap.error('Expected 1 to 256 complete 1920x1088 I420 frames and a nonempty scene name')
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        ap.error('Output directory must be empty')
    folder = args.sim.resolve(strict=True).parent
    variant = None
    if (folder/'drone.json').is_file() or (folder/'probe/config.json').is_file():
        subprocess.run(['sha256sum','--quiet','-c','drone.sha256'],cwd=folder,check=True)
        variant = json.loads((folder/'drone.json').read_text())
        if variant['av2_key_qindex'] != 80:
            from drone_quant import install
            install(variant['av2_key_qindex'],variant.get('adaptive',False))
    capture, timings = replay(args.sim.resolve(strict=True), args.raw, args.out, count, args.scene)
    if variant:
        capture['variant'] = variant
        (args.out/'capture.json').write_text(json.dumps(capture,indent=2)+'\n')
    score(args.out, capture, timings)
    print(f'PLAYBACK_PASS frames={count} beats_per_frame={READ_BEATS} bursts_per_frame={BURSTS}')


if __name__ == '__main__':
    main()
