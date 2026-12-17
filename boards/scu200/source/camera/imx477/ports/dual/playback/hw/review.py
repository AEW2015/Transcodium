"""Review complete, paired hardware runs in the SCU200 notebook."""
from html import escape
from itertools import accumulate
import json
from pathlib import Path
from statistics import fmean

from drone_profiles import FIXED, LABELS

HERE = Path(__file__).resolve().parent
MANIFEST = json.loads((HERE.parent/'clips.json').read_text())
INFO = json.loads((HERE/'media/full_clips.json').read_text())
COLORS = ('#91ccff', '#54dec5')
CODECS = ('AV01', 'AV02')


def _trace(title, data, ylabel, start=0, threshold=None):
    top = 100 if threshold else 5*(1 + int(max(map(max, data))/5))
    end = start + len(data[0])-1
    render = ['<svg viewBox="0 0 920 182" width="100%" role="img" aria-label="'+escape(title)+'">',
              '<g font-family="system-ui,sans-serif" font-size="12" fill="#cddceb">',
              f'<text x="8" y="16" font-weight="bold">{title} · {ylabel}</text>']
    def y(v):
        return 153-119*v/top
    def x(i):
        return 50 + 850*i/end
    for v in (top, top/2, 0):
        render.append(f'<text x="39" y="{y(v)+4}" text-anchor="end">{v:g}</text>'
                      f'<path d="M50 {y(v)} H900" stroke="#35465c"/>')
    if threshold:
        render.append(f'<path d="M50 {y(threshold)} H900" stroke="#ffba67" stroke-dasharray="4 4"/>'
                      f'<text x="39" y="{y(threshold)+4}" fill="#ffba67" text-anchor="end">{threshold}</text>')
    for i in range(5):
        render.append(f'<text x="{x(end*i/4)}" y="172" text-anchor="middle">{end*i/120:.1f}s</text>')
    for samples, color in zip(data, COLORS):
        points = ' '.join(f'{x(i):.2f},{y(v):.2f}' for i,v in enumerate(samples, start))
        render.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="1.6" opacity=".88"/>')
    return ''.join(render)+'</g></svg>'


def panel(folder, expect_profile=None, *, expect_scene=None):
    """Only present a complete yuy8 hardware capture with matching score data."""
    folder = Path(folder)
    capture = json.loads((folder/'capture.json').read_text())
    result = json.loads((folder/'results.json').read_text())
    clip, n = capture['scene'], capture['count']
    if (capture['source'] != 'SCU200 yuy8 LPDDR5 replay' or capture['profile'] not in LABELS or
            (expect_profile is not None and capture['profile'] != expect_profile) or
            (expect_scene is not None and clip != expect_scene) or
            n != INFO[clip]['frames'] or n != capture['verified_frames'] or
            any(capture[k] != result[k] for k in ('source', 'scene', 'count', 'profile', 'transport'))):
        raise ValueError('Expected a complete, verified hardware run')
    names = ('AV1 Event', 'AV2 Pilot') if capture['profile'] == FIXED else ('AV1', 'AV2')
    src = MANIFEST[clip]
    credit = (f'<a style="color:#b7cfe8" href="{escape(src["source_url"])}">{escape(src["author"])}</a>'
              f' · <a style="color:#b7cfe8" href="{escape(src["license_url"])}">{escape(src["license"])}</a>')
    html = ['<section style="background:#0b1422;color:#edf5ff;padding:18px;border-radius:8px;'
            'font:14px system-ui,sans-serif;max-width:1120px">',
            f'<div style="color:#b7cfe8">SCU200 · LPDDR5 · {LABELS[capture["profile"]]} &nbsp; / &nbsp; {n:,} frames · {n/30:.2f} s &nbsp; / &nbsp; {credit}</div>',
            f'<h3 style="color:white">{escape(src["title"])}</h3>',
            '<table style="color:#edf5ff;width:100%;text-align:right;font-size:14px">'
            '<tr><th>Stream</th><th>Mb/s</th><th>Peak 1 s</th><th>Mean VMAF</th>'
            '<th>5th percentile</th><th>Frames &gt;90</th><th>Keys</th></tr>']
    rates, values = [], []
    for codec, name, color in zip(CODECS, names, COLORS):
        meta = result[codec]
        rows = capture['rows'][codec]
        quality = json.loads((folder/codec/'scores.json').read_text())['frames']
        scores = [f['metrics']['vmaf'] for f in quality]
        total = list(accumulate((r['packet_bytes'] for r in rows), initial=0))
        windows = [(b-a)*8e-6 for a,b in zip(total, total[30:])]
        if (len(rows) != n or any(r['profile'] != capture['profile'] for r in rows)
                or len(scores) != n or total[-1] != meta['native_bytes']
                or meta['visible_sha256'] != INFO[clip]['i420']
                or abs(fmean(scores)-meta['mean_vmaf']) > 1e-5):
            raise ValueError('Incomplete or mismatched rate and quality timelines')
        rates.append(windows)
        values.append(scores)
        html.append(f'<tr><td style="color:{color};font-weight:bold">{name}</td>'
                    f'<td>{meta["mbps_at_30fps"]:.2f}</td><td>{max(windows):.2f}</td>'
                    f'<td>{meta["mean_vmaf"]:.2f}</td><td>{meta["p05_vmaf"]:.2f}</td>'
                    f'<td>{meta["frames_above_90"]/n:.1%}</td><td>{meta["keyframes"]/n:.1%}</td></tr>')
    html.extend(['</table><br>', _trace('Rolling one-second rate', rates, 'Mb/s', start=29),
                 _trace('Visible picture quality', values, 'VMAF', threshold=90)])
    p = capture['enqueue_to_reap_ms']
    html.append(f'<div style="color:#bed4eb">FPGA starts {capture["start_fps"]:.3f} fps · '
                f'Host throughput {capture["transport"]["fps"]:.3f} fps · '
                f'{capture["extended_periods"]:,} extended intervals · '
                f'Queued transfer p50 / p95 {p["p50"]:.2f} / {p["p95"]:.2f} ms</div></section>')
    return ''.join(html)
