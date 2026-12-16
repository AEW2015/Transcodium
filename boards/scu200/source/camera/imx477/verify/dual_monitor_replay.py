"""Replay a scored cam8 recording or archived cam7 + adaptive AV1 on the same pixels."""
import argparse
from collections import deque
from contextlib import ExitStack
from hashlib import sha256
from itertools import accumulate
import json
from pathlib import Path
from statistics import fmean
import sys
from time import monotonic, monotonic_ns, sleep
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'host'))
from av2_benchmark import MODEL, adaptive_replay, compare, file_hash, packets, require
from cam7 import RAW_BYTES, TICKS, VISIBLE_BYTES
from cam8 import recorded_profile
from dual_capture import check_av2_headers
from dual_monitor import run
from dual_monitor_view import panel


CODECS = ('AV01', 'AV02')


def _inputs(folder):
    capture = json.loads((folder/'capture.json').read_text())
    profile = None
    if capture['format'] == 'CPR8':
        profile = recorded_profile(capture)
        summary = json.loads((folder/'results.json').read_text())
        require(summary.get('profile') == capture.get('profile') and
                all(summary[k] == capture[k] for k in
                    ('format', 'source', 'scene', 'count', 'supplied_image_sha256')),
                'Mismatched cam8 manifest and score report')
        rows = [capture['rows'][codec] for codec in CODECS]
        require(all(len(records) == capture['count'] for records in rows), 'Bad cam8 row count')
        check_av2_headers(folder, profile, rows[1])
        for i, (a, b) in enumerate(zip(*rows)):
            require(all(a[k] == b[k] for k in ('sensor_id', 'ticks', 'raw_sha256')),
                    f'Unmatched cam8 input at {i}')
        entries = [(summary[c], folder/f'{c}.ivf', folder/c/'decoded.i420', folder/c/'scores.json')
                   for c in CODECS]
        origin = capture['source']
    else:
        require(capture['format'] == 'CPR7' and capture['clock_hz'] == TICKS,
                'Expected a cam7 or cam8 paired recording')
        av2 = json.loads((folder/'quality.json').read_text())
        av1 = adaptive_replay(folder/'adaptive-av1', av2['scene'])
        model = folder/'adaptive-av1'/'combined'
        # cam7 records only AV2. The adaptive model manifest authenticates
        # the complete AV1 IVF rather than individual AV1 packet hashes.
        rows = [None, capture['frames']]
        entries = [(av1, model/'output.ivf', model/'visible.i420', model/'score.json'),
                   (av2, folder/'av2.ivf', folder/'decoded.i420', folder/'scores.json')]
        origin = 'archived cam7 + modeled AV1'
    compare(entries[0][0], entries[1][0])
    total = len(rows[1])
    require((folder/'reference.i420').stat().st_size == total*RAW_BYTES, 'Wrong raw size')
    scores = []
    for codec, records, (result, ivf, decoded, path) in zip(CODECS, rows, entries):
        require(result['frames'] == total and result['model'] == MODEL and
                result['scene'] == capture['scene'] and file_hash(ivf) == result['ivf_sha256'],
                f'Changed {codec} recording or model')
        require(decoded.stat().st_size == total*VISIBLE_BYTES, f'Wrong {codec} decoded size')
        if records is not None:
            require(result['key_indices'] == [i for i, r in enumerate(records) if r['key']],
                    f'Changed {codec} key flags')
        report = json.loads(path.read_text())
        require(report['version'] == result['vmaf_version'] and len(report['frames']) == total,
                f'Incomplete or incompatible {codec} VMAF report')
        values = []
        for i, frame in enumerate(report['frames']):
            score = frame['metrics']['vmaf']
            require(frame['frameNum'] == i and 0 <= score <= 100, f'Bad {codec} VMAF at {i}')
            values.append(score)
        require(abs(fmean(values)-result['mean_vmaf']) < 1e-5, f'Changed {codec} score report')
        scores.append(values)
    return origin, rows, entries, scores, profile


def verify(folder, *, batch=6, example=None, frames=None):
    origin, metadata, entries, scores, profile = _inputs(folder)
    rows = metadata[1]
    n = len(rows) if frames is None else frames
    require(1 < n <= len(rows), 'Choose at least two available frames')
    base = rows[0]['sensor_id']
    checked = deque(maxlen=30)
    count = rendered = compared = 0
    # Only the small score and capture metadata are indexed in memory.
    # Keep a single reusable stock frame, independent of recording length.
    reference = bytearray(VISIBLE_BYTES)

    keys = [set(item[0]["key_indices"]) for item in entries]

    def source():
        streams = [packets(item[1], codec, len(rows)) for item, codec in zip(entries, CODECS)]
        started = monotonic()
        with (folder/'reference.i420').open('rb') as raw:
            for i in range(n):
                row = rows[i]
                data = raw.read(RAW_BYTES)
                require(sha256(data).hexdigest() == row['raw_sha256'], f'Changed input at {i}')
                native = [next(s) for s in streams]
                for codec, records, packet in zip(CODECS, metadata, native):
                    if records is not None:
                        require(len(packet) == records[i]['packet_bytes'] and
                                sha256(packet).hexdigest() == records[i]['packet_sha256'],
                                f'Changed {codec} packet at {i}')
                sleep(max(0, started+(row['ticks']-rows[0]['ticks'])/TICKS-monotonic()))
                now = monotonic_ns()
                info = dict(sensor_id=row['sensor_id'], ticks=row['ticks'], completed_ns=now, packet_ns=now)
                x, y = [SimpleNamespace(**info, key=i in key, packet=p) for key, p in zip(keys, native)]
                yield SimpleNamespace(**info, av1=x, av2=y, raw=data, profile=profile)

    def check(sid, x, y):
        nonlocal count, compared
        i = sid-base
        require(not checked or i > checked[-1][0], 'Duplicate or reversed score')
        # A prefix's last Motion2 sample has no following frame. The full
        # recording's score at that position has a different right neighbor.
        if n == len(rows) or i != n-1:
            for codec, value, sequence in zip(CODECS, (x, y), scores):
                require(abs(value-sequence[i]) < 1e-5, f'{codec} VMAF differs at sensor ID {sid}')
            compared += 1
        checked.append((i, x, y))
        count += 1

    def render(a, b, **values):
        nonlocal rendered
        i = values['sensor_id']-base
        require(0 <= i < n, 'Displayed a frame outside the replay')
        for codec, picture, stream in zip(CODECS, (a, b), stock):
            stream.seek(i*VISIBLE_BYTES)
            require(stream.readinto(reference) == VISIBLE_BYTES and reference == picture,
                    f'{codec} decoded pixels differ at sensor ID {base+i}')
        if i:
            anchor = max(0, i-30)
            elapsed = (rows[i]['ticks']-rows[anchor]['ticks'])/TICKS
            require(abs(values['fps']-(i-anchor)/elapsed) < 1e-8, 'Wrong sensor cadence')
            for k, rate in enumerate(values['mbps']):
                expected = sum(sizes[k][anchor+1:i+1])*8e-6/elapsed
                require(abs(rate-expected) < 1e-8, f'Bad {CODECS[k]} bitrate at {i}')
            require(values['history'][-1] == values['mbps'], 'History is offset')
        require(values['packet_bytes'] == tuple(seq[i] for seq in sizes), 'Wrong packet size label')
        require(values['peak_packet_bytes'] == tuple(seq[i] for seq in largest), 'Wrong largest packet')
        require(values['peak_30_mbps'] == tuple(seq[i] for seq in peaks), 'Wrong session rate peak')
        expected_keys = tuple(tuple(j in key for key in keys) for j in range(max(0,i-149), i+1))
        require(values['keys'] == expected_keys, 'Key marks are offset from the video')
        rendered += 1
        jpg = panel(a, b, **values)
        if values.get('status') == 'FINAL':
            require(i == n-1 and values['lag'] == 0, 'Tail was not scored')
            for k, value in enumerate(values['vmaf']):
                require(abs(value-fmean(row[k+1] for row in checked)) < 1e-5, 'Bad final mean')
            if example:
                example.write_bytes(jpg)

    sizes = [[r['packet_bytes'] for r in records] if records is not None else
             [len(p) for p in packets(entry[1], codec, len(rows))]
             for codec, records, entry in zip(CODECS, metadata, entries)]
    largest = [list(accumulate(seq[:n], max)) for seq in sizes]
    peaks = []
    for seq in sizes:
        prefix = list(accumulate(seq[:n], initial=0))
        windows = (8*(a-b)/1e6 for a,b in zip(prefix[30:], prefix))
        peaks.append([None]*min(n,29) + list(accumulate(windows, max)))
    with ExitStack() as stack:
        stock = [stack.enter_context(item[2].open('rb')) for item in entries]
        stats = run(source(), render, batch=batch, on_score=check)
    require(stats['profile'] == profile and count == stats['scored_frames'] and
            count+stats['score_skipped'] == n and
            stats['frames'] == n and rendered == stats['previews']+1 and not stats['score_error'],
            'Incomplete comparison')
    for codec, seq, peak in zip(('av1','av2'), sizes, peaks):
        require(stats[codec]['peak_30_mbps'] == peak[-1]
                and stats[codec]['peak_packet_bytes'] == max(seq[:n]), f'Bad final {codec} peaks')
    stats.update(stock_panel_pairs_checked=rendered, score_pairs_checked=compared)
    print('DUAL_REPLAY_PASS', origin, json.dumps(stats, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('recording', type=Path)
    p.add_argument('--batch', type=int, default=6)
    p.add_argument('--frames', type=int)
    p.add_argument('--example', type=Path)
    args = p.parse_args()
    verify(args.recording, batch=args.batch, frames=args.frames, example=args.example)
