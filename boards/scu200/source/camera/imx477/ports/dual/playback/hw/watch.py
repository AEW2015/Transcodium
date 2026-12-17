#!/usr/bin/env python3
"""Bundle recorded pairs and clickable timelines for an offline browser."""
import argparse
from base64 import b64encode
from hashlib import sha256
from html import escape
from itertools import accumulate
import json
from os.path import relpath
from pathlib import Path
from urllib.parse import quote

from drone_profiles import FIXED, LABELS
from review import INFO, MANIFEST, panel

CLIPS = {name: src['short_title'] for name, src in MANIFEST.items() if name in INFO}
TOP = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SCU200 • Drone flight comparison</title>
<style>
:root{color-scheme:dark;background:#070e18;color:#edf5ff;font:15px system-ui,sans-serif}
body{max-width:1100px;margin:18px auto 48px;padding:0 12px;font-variant-numeric:tabular-nums}
h1{font-size:clamp(21px,3vw,29px);margin:0} p,small{color:#bed4eb;line-height:1.5}
header,nav,.seek{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
header{justify-content:space-between;margin-bottom:10px}button{background:#112238;color:#dbeaff;
font:inherit;font-size:14px;font-weight:600;cursor:pointer;border:1px solid #35516e;border-radius:7px;padding:7px 12px}
button:hover,button:focus-visible{border-color:#91ccff}button[aria-pressed=true]{color:#061425;
background:#54dec5;border-color:#54dec5}video{display:block;width:100%;aspect-ratio:1280/424;
border-radius:8px;background:#0b1422}.seek{margin:12px 0}.seek small{margin-left:auto}
.streams{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:12px 0}
.streams div{padding:8px 12px;border-radius:8px;background:#112238}
.streams b{display:inline-block;color:#91ccff;margin-right:12px}.streams div+div b{color:#54dec5}
svg{cursor:crosshair;touch-action:pan-y}th,td{padding:3px}th:first-child,td:first-child{text-align:left}
h3{margin:8px 0 14px}section{overflow-x:auto}section svg{display:block;min-width:480px}
summary{cursor:pointer}footer{margin-top:14px;color:#aac1d9;font-size:14px;line-height:1.6}
</style>
<header><h1>SCU200 &nbsp;·&nbsp; Drone flights</h1><nav aria-label="Select flight">"""
SCRIPT = """
<footer>Both encoders read the same 1080p30 images from SCU200 LPDDR5. Overlays show the native
bitrate over the last 30 frames (available frames during the first second) and per-frame VMAF v0.6.1
from full-resolution decodes. Videos are scaled H.264 viewing copies.
The orange line marks 90 VMAF. The peak shortcut selects the last frame of the busiest AV2 second.</footer>
<script>
const clips = Array.from(document.querySelectorAll('article'));
const tabs = Array.from(document.querySelectorAll('nav button'));
function show(i) {
  clips.forEach((clip,j) => {
    if (i!==j) clip.querySelector('video').pause();
    clip.hidden = i!==j;
    tabs[j].setAttribute('aria-pressed', String(i===j));
  });
}
tabs.forEach((tab,i) => tab.onclick = () => show(i));
clips.forEach(clip => {
  const movie = clip.querySelector('video'), last = Number(clip.dataset.last);
  const lines = [];
  function jump(frame) {
    movie.pause();
    movie.currentTime=(Math.max(0,Math.min(last,Math.round(frame)))+0.1)/30;
  }
  for(const svg of clip.querySelectorAll('svg')){
    const line=document.createElementNS('http://www.w3.org/2000/svg','path');
    line.setAttribute('d','M0 34V153'); line.setAttribute('stroke','#fff');
    line.setAttribute('stroke-width','1.25');svg.appendChild(line);lines.push(line);
    svg.onclick=e=>{
      const x=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse()).x;
      jump((x-50)/850*last);
    };
  }
  function mark() {
    const f = Math.min(last, Math.floor(movie.currentTime*30+0.0001));
    for(const line of lines) line.setAttribute('transform','translate('+(50+850*f/last)+' 0)');
  }
  movie.addEventListener('timeupdate',mark);movie.addEventListener('seeked',mark);mark();
  for(const button of clip.querySelectorAll('button'))
    button.onclick=()=>jump(Number(button.dataset.frame));
});
show(0);
</script></html>"""


def checked_preview(folder):
    """Reject stale Event/Pilot previews. Older exports predate the score marker."""
    folder = Path(folder)
    movie = folder / 'preview.mp4'
    report = (folder / 'results.json').read_bytes()
    # preview.py writes the title and comment into the fast-start MP4 header.
    with movie.open('rb') as stream:
        header = stream.read(1 << 20)
    if json.loads(report)['profile'] == FIXED:
        marker = b'SCU200 results ' + sha256(report).hexdigest().encode('ascii')
        if marker not in header or b'AV1 EVENT and AV2 PILOT' not in header:
            raise ValueError(f'Unmatched Event/Pilot preview in {folder}. Regenerate with preview.py')
    elif b'AV1 EVENT and AV2 PILOT' in header:
        raise ValueError(f'Unexpected Event/Pilot preview in {folder}')
    return movie


def article(root, clip, *, expect_profile=None, link_from=None):
    folder = root / clip
    plots = panel(folder, expect_profile=expect_profile)
    data = json.loads((folder / 'capture.json').read_text())
    if data['scene'] != clip:
        raise ValueError(f'Wrong clip in {folder}')
    sizes = [r['packet_bytes'] for r in data['rows']['AV02']]
    totals = list(accumulate(sizes, initial=0))
    rolling = [b-a for a, b in zip(totals, totals[30:])]
    peak = rolling.index(max(rolling)) + 29
    report = json.loads((folder / 'results.json').read_text())
    worst = report['AV02']['worst_index']
    jumps = [('Start', 0)]
    for name, info in MANIFEST['tests'].items():
        if info['clip'] == clip:
            jumps.append((info.get('label', name.split('-')[-1].capitalize()), info['start']))
    jumps += [('AV2 peak rate', peak), ('AV2 lowest VMAF', worst)]
    buttons = ''.join(f'<button data-frame="{i}">{escape(label)} · {i/30:.2f}s</button>'
                      for label, i in jumps)
    movie = checked_preview(folder)
    if link_from is None:
        src = 'data:video/mp4;base64,' + b64encode(movie.read_bytes()).decode('ascii')
    else:
        src = quote(Path(relpath(movie, link_from)).as_posix())
    names = ('AV1 Event', 'AV2 Pilot') if data['profile'] == FIXED else ('AV1', 'AV2')
    streams = ''.join(f'<div><b>{name}</b> <small>Mean {report[key]["mbps_at_30fps"]:.2f} Mb/s'
                      f' · {report[key]["mean_vmaf"]:.2f} VMAF</small></div>'
                      for name, key in zip(names, ('AV01', 'AV02')))
    return (f'<article data-last="{len(sizes)-1}"><div class="streams">{streams}</div>'
            f'<video controls playsinline preload="metadata" '
            f'aria-label="{escape(CLIPS[clip])} {names[0]} and {names[1]}" src="{src}"></video>'
            f'<div class="seek">{buttons}<small>Click a chart to seek</small></div>{plots}</article>')


def export(root, output, clips=CLIPS, *, linked=False, expect_profile=None):
    tabs = ''.join(f'<button>{escape(CLIPS[name])}</button>' for name in clips)
    articles = ''.join(article(root, clip, expect_profile=expect_profile,
                               link_from=output.parent if linked else None) for clip in clips)
    with output.open('x', encoding='utf-8') as f:
        f.write(TOP + tabs + '</nav></header>' + articles + SCRIPT)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path, help='Directory with scored flights and previews')
    parser.add_argument('output', type=Path, help='New HTML file')
    parser.add_argument('--clips', nargs='+', choices=CLIPS, default=list(CLIPS),
                        help='Show selected flights in the requested order')
    parser.add_argument('--linked', action='store_true',
                        help='Keep MP4s external and link by relative path instead of embedding')
    parser.add_argument('--expect-profile', type=lambda s: int(s, 0), choices=LABELS, metavar='ID',
                        help='Require this hardware CPR8 ID, e.g. 0x80380a80')
    args = parser.parse_args()
    export(args.root, args.output, args.clips, linked=args.linked, expect_profile=args.expect_profile)
