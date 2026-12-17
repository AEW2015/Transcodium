#!/usr/bin/env python3
"""Validate matched replays and export report, per-picture measurements and plots."""
import argparse
import base64
import csv
import hashlib
import json
from math import ceil, isclose
from pathlib import Path
from statistics import fmean

HERE = Path(__file__).resolve().parent
MANIFEST = json.loads((HERE/'clips.json').read_text())
ORDER = {'rockies-slow': 'Rockies slower', 'rockies-fast': 'Rockies faster',
         'coast-slow': 'Coast slower', 'coast-fast': 'Coast faster', 'town': 'Calvillo drift'}
HZ = 187500000
PERIOD = HZ // 30
LAST_WORD = 16384 + (37500*1079 + 35*959)//14


def require(ok, why):
    if not ok:
        raise ValueError(why)


def load(p):
    return json.loads(p.read_text())


def digest(p):
    with p.open('rb') as s:
        return hashlib.file_digest(s, 'sha256').hexdigest()


def ms(t):
    return round(1000*t/HZ, 6)


def p95(a):
    return sorted(a)[ceil(.95*len(a))-1]


def rows_for(base, key, control=None, q=128):
    test = MANIFEST['tests'][key]
    src = MANIFEST[test['clip']]
    d = base/key
    ref = load((control or base)/'inputs'/key/'input.json')
    results = load(d/'results.json')
    n = test['frames'] if control is None else 30
    if control is not None:
        require(results['variant']['adaptive'] and results['variant']['av2_key_qindex']==q,
                'Expected matching drone adaptive capture')
        full=load(control/key/'capture.json')
        actual=load(d/'capture.json')
        for codec in ('AV01','AV02'):
            require([r['raw_sha256'] for r in full['rows'][codec][:n]]==
                    [r['raw_sha256'] for r in actual['rows'][codec]], 'Different input prefix')
    else:
        require('variant' not in results, 'Use the original baseline')
    require(ref['sha256'] == src['sha256'] and all(ref[k] == test[k] for k in
            ('frames','start','raw_sha256','ddr_sha256')), f'Input digest or range mismatch for {key}')
    require(results['count'] == n and results['scene'] == key and results['profile'] == 0x80380650
            and results['clock_hz'] == HZ and results['source'] == 'cam8 Verilator playback simulation',
            f'Incorrect capture for {key}')
    with (d/'timings.csv').open() as f:
        times = [{k: int(v) for k,v in r.items()} for r in csv.DictReader(f)]
    require([r['frame'] for r in times] == list(range(n)), f'Incomplete capture for {key}')
    frames = []
    for r in times:
        origin = r['first_planar']
        end = origin + r['pair_done']
        pause = origin + r['last_input'] - LAST_WORD
        require(0 <= pause and end < r['period'] == PERIOD and r['read_beats'] == 129600
                and r['burst_count'] == 8100, f'Bad playback timing {key} {r["frame"]}')
        frames.append(dict(scene=key, frame=r['frame'], source_frame=test['start']+r['frame'],
                           pair_ms=ms(end), pause_ms=ms(pause)))
    summaries = []
    for codec,tag in [('AV01','av1'),('AV02','av2')]:
        c = results[codec]
        scores = load(d/codec/'scores.json')['frames']
        require([v['frameNum'] for v in scores] == list(range(n)) and c['frames'] == n and
                c['model'] == 'vmaf_v0.6.1' and c['ivf_sha256'] == digest(d/(codec+'.ivf')) and
                (control is not None or c['reference_sha256'] == ref['raw_sha256']) and
                c['visible_sha256'] == results['AV01']['visible_sha256'], f'Bad {codec} reference or decode')
        vmaf = [f['metrics']['vmaf'] for f in scores]
        sizes = [t[tag+'_packet_bytes'] for t in times]
        peaks = [sum(sizes[i-29:i+1])*8e-6 for i in range(29,n)]
        require(isclose(fmean(vmaf),c['mean_vmaf']) and sum(sizes)==c['native_bytes'] and
                [i for i,r in enumerate(times) if r[tag+'_key']] == c['key_indices'],
                f'Score or packet size mismatch for {key} {codec}')
        for i,(r,f) in enumerate(zip(times, frames, strict=True)):
            f[tag+'_key'] = r[tag+'_key']
            f[tag+'_bytes'] = sizes[i]
            f[tag+'_vmaf'] = vmaf[i]
            for name in ('first_byte','last_byte','first_payload'):
                f[tag+'_'+name+'_ms'] = ms(r['first_planar']+r[tag+'_'+name])
        key_scores = [score for score,f in zip(vmaf,frames) if f[tag+'_key']]
        inter_scores = [score for score,f in zip(vmaf,frames) if not f[tag+'_key']]
        first = [f[tag+'_first_byte_ms'] for f in frames]
        last = [f[tag+'_last_byte_ms'] for f in frames]
        payload = [f[tag+'_first_payload_ms'] for f in frames]
        pair = [f['pair_ms'] for f in frames]
        summaries.append(dict(scene=key, codec=tag.upper(), start_s=test['start']/30,
            flow_px=test['flow_px'], frames=n, keys=len(c['key_indices']),
            mean_mbps=round(fmean(sizes)*240e-6,6), peak_1s_mbps=round(max(peaks),6),
            peak_packet_bytes=max(sizes), mean_vmaf=round(fmean(vmaf),6), min_vmaf=min(vmaf),
            key_vmaf=round(fmean(key_scores),6), inter_vmaf=round(fmean(inter_scores),6) if inter_scores else None,
            above_90=sum(v>90 for v in vmaf), first_min_ms=min(first), first_max_ms=max(first),
            payload_min_ms=min(payload), payload_max_ms=max(payload),
            last_min_ms=min(last), last_p95_ms=p95(last), last_max_ms=max(last),
            pair_max_ms=max(pair), pause_max_ms=max(f['pause_ms'] for f in frames)))
    return summaries, frames, results['simulator_sha256']


def save_table(path, rows):
    with path.open('w',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=rows[0].keys(),lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def markdown(all_rows, s):
    m = ['# Drone playback on SCU200 · AV1 and AV2', '',
         'RTL simulation of the cam8 detail encoders with a simulated DDR source. Each row covers '
         '120 frames at 1080p30. Slower and faster refer to image motion within the same flight.', '',
         '| Scene | Flow px/frame | Codec | Mean Mb/s | Peak 1 s Mb/s | Mean VMAF | Min VMAF | Frames > 90 | Keys |',
         '|---|---:|---|---:|---:|---:|---:|---:|---:|']
    for r in all_rows:
        m.append(f'| {ORDER[r["scene"]]} | {r["flow_px"]:.2f} | {r["codec"]} | {r["mean_mbps"]:.2f} | '
                 f'{r["peak_1s_mbps"]:.2f} | {r["mean_vmaf"]:.2f} | {r["min_vmaf"]:.2f} | '
                 f'{r["above_90"]}/120 | {r["keys"]} |')
    m += ['', '## Quality by frame type', '',
          '| Scene | Codec | Key VMAF | Inter VMAF |', '|---|---|---:|---:|']
    for r in all_rows:
        inter = '—' if r['inter_vmaf'] is None else f'{r["inter_vmaf"]:.2f}'
        m.append(f'| {ORDER[r["scene"]]} | {r["codec"]} | {r["key_vmaf"]:.2f} | {inter} |')
    m += ['', 'Rates include native packet headers. The peak is the largest sliding sum of 30 frames. '
          'Scores use the 1920 × 1080 visible area and vmaf_v0.6.1. The two encoders ran at their '
          'current settings. Bitrate and quality can both change.', '',
          '## Simulated latency in milliseconds', '',
          'All times start at the playback request. First and last refer to accepted entropy bytes. '
          'Payload marks the first accepted 64-bit word for this codec on CPR8. '
          'The formatter waits for a 128-byte record or the end of the tile. Pair ends at the accepted '
          'CPR8 footer and includes both streams and raw video. '
          'The 187.5 MHz model includes a 0.087 ms prefill and randomized read stalls. '
          'It excludes upload, camera, PCIe, software and display.', '',
          '| Scene | Codec | First range | Payload range | Last range | Last p95 | Pair max | Input pause max |',
          '|---|---|---:|---:|---:|---:|---:|---:|']
    for r in all_rows:
        m.append(f'| {ORDER[r["scene"]]} | {r["codec"]} | {r["first_min_ms"]:.3f}–{r["first_max_ms"]:.3f} | '
                 f'{r["payload_min_ms"]:.3f}–{r["payload_max_ms"]:.3f} | '
                 f'{r["last_min_ms"]:.2f}–{r["last_max_ms"]:.2f} | {r["last_p95_ms"]:.2f} | '
                 f'{r["pair_max_ms"]:.2f} | {r["pause_max_ms"]:.2f} |')
    peak = max(r['pair_max_ms'] for r in all_rows)
    m += ['', f'All 600 pairs met the modeled 33.33 ms deadline. The tightest margin was {1000/30-peak:.2f} ms. '
          'The DDR source can pause on backpressure. A live sensor can overflow under the same load.', '',
          '## Faster versus slower sections', '']
    for i,flight in [(0,'Rockies'),(4,'Washington coast')]:
        for a,b in zip(all_rows[i:i+2],all_rows[i+2:i+4]):
            m.append(f'- {flight} {a["codec"]} averaged {100*(b["mean_mbps"]/a["mean_mbps"]-1):+.1f}% '
                     f'in bitrate and {b["mean_vmaf"]-a["mean_vmaf"]:+.2f} VMAF points in the faster window.')
    m += ['', 'Each comparison samples two four-second windows. Texture, contrast and camera movement '
          'vary together. Each coastal window has 24 near-duplicate frame pairs after 23.976 to 30 fps '
          'resampling. The Rockies and town windows have none.', '',
          'See [the method and sources](README.md), [scene totals](summary.csv) and [frame data](frames.csv).',
          '', f'Verilator executable SHA-256 `{s}`.', '']
    return '\n'.join(m)


def chart_page(frames, movie=None, q=128):
    """Embed an optional local video so the review also works offline in Jupyter."""
    n = len(frames)//len(ORDER)
    require(n in (30,120), 'Expected 30 or 120 frames per scene')
    require(list(dict.fromkeys(r['scene'] for r in frames)) == list(ORDER), 'Unexpected scene order')
    require([(r['scene'],r['frame']) for r in frames] ==
            [(k,i) for k in ORDER for i in range(n)], 'Unexpected frame order')
    src = ('data:video/mp4;base64,'+base64.b64encode(movie.read_bytes()).decode()
           if movie is not None else None)
    html = (HERE/'charts.html.in').read_text()
    html = (html.replace('@COUNT@',str(n)).replace('@END@',str(n-1))
            .replace('@DURATION@','four-second' if n==120 else 'one-second')
            .replace('@PROFILE@','CAM8 DETAIL' if n==120 else f'DRONE · Q{q} ADAPTIVE'))
    return (html.replace('@SCENES@',json.dumps(ORDER)).replace('@MOVIE@',json.dumps(src))
            .replace('@TRACE@',json.dumps(frames,separators=(',',':'))))


def review_csv(csv_path, movie=None, q=128):
    with csv_path.open() as f:
        frames = [{k: v if k=='scene' else float(v) for k,v in r.items()}
                  for r in csv.DictReader(f)]
    return chart_page(frames,movie,q)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('base',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--movie',type=Path,help='Optional preview.py output to embed')
    args = p.parse_args()
    data, frames, hashes = [], [], set()
    for key in ORDER:
        summary, trace, digest_id = rows_for(args.base,key)
        data.extend(summary)
        frames.extend(trace)
        hashes.add(digest_id)
    require(len(hashes)==1, 'Mixed simulator builds')
    args.out.mkdir(parents=True,exist_ok=True)
    save_table(args.out/'summary.csv',data)
    save_table(args.out/'frames.csv',frames)
    doc = markdown(data,hashes.pop())
    if 'replay_segments' in load(args.base/'rockies-fast/results.json'):
        doc += ('\nFast Rockies uses two overlapping simulation runs. Both codecs matched on frames '
                '100–104. The streams were joined at the dual keyframe at index 104 before continuous '
                'decoding. See [recovery details](README.md#recovery-of-the-recorded-run).\n')
    (args.out/'RESULTS.md').write_text(doc)
    (args.out/'drone.html').write_text(chart_page(frames,args.movie))
    print('REPORT_PASS',len(frames),'pairs',len(data),'summaries')


if __name__=='__main__':
    main()
