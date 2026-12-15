"""Synchronized AV1 and VMAF plots, driven only by paired sensor samples."""
import json
import math
from pathlib import Path


def timeline(rows, metrics, *, save_to=None):
    """Return notebook SVG and optionally save it with a standalone cursor view."""
    if len(rows) < 2 or any(a.tick >= b.tick or a.tick_hz != b.tick_hz
                            for a, b in zip(rows, rows[1:])):
        raise ValueError("Expected at least two ordered pairs on the same sensor clock")
    run = metrics(rows, window=len(rows))
    window = min(30, len(rows)-1)
    # Use the same up-to-30-interval estimator as the preview, even at start.
    recent = [metrics(rows[max(0, i-30):i+1]) for i in range(len(rows))]
    seconds = [(r.tick-rows[0].tick)/r.tick_hz for r in rows]
    rates = [m['av1_mbps'] for m in recent]
    scores = [r.vmaf for r in rows]
    means = [m['mean_vmaf'] for m in recent]
    peak = max(range(window, len(rows)), key=rates.__getitem__)
    worst = scores.index(min(scores))
    left, right = 90, 1158
    xs = [left+(right-left)*t/seconds[-1] for t in seconds]
    blue, mint, gold = '#78c4ff', '#64e9cd', '#ffbf66'
    ink, muted, grid = '#f1f6ff', '#adc1d7', '#253851'
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="730" '
           'viewBox="0 0 1200 730" style="max-width:100%;height:auto" '
           'font-family="DejaVu Sans, sans-serif">',
           '<title>SCU200 AV1 payload bitrate and VMAF by camera timestamp</title>',
           '<rect width="1200" height="730" rx="14" fill="#0c1625"/>']

    def text(x, y, label, size=16, color=muted, anchor='start', bold=False):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" '
                   f'font-weight="{700 if bold else 400}" fill="{color}">{label}</text>')

    def line(x1, y1, x2, y2, color=grid, width=1, dash='none'):
        svg.append(f'<path d="M{x1} {y1}L{x2} {y2}" stroke="{color}" '
                   f'stroke-width="{width}" stroke-dasharray="{dash}"/>')

    def plot(ys, start, color, width, stop=None, dash="none"):
        points = ' '.join(f'{xs[i]:.2f},{ys[i]:.2f}'
                          for i in range(start, stop or len(ys)))
        svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="{width}" '
                   f'stroke-linejoin="round" stroke-linecap="round" '
                   f'stroke-dasharray="{dash}" points="{points}"/>')

    def dot(i, y, color):
        svg.append(f'<circle cx="{xs[i]:.2f}" cy="{y:.2f}" r="5" '
                   f'fill="{color}" stroke="#0c1625" stroke-width="2"/>')

    def axis(top, bottom, low, high):
        def ypos(value):
            return bottom-(bottom-top)*(value-low)/(high-low)
        for j in range(5):
            value = low + j*(high-low)/4
            y = ypos(value)
            line(left, y, right, y)
            text(left-14, y+5, f'{value:.2f}'.rstrip('0').rstrip('.'), 15, anchor='end')
        return ypos

    text(40, 45, 'AV1 bitrate and VMAF', 30, ink, bold=True)
    text(right, 43, f"SCU200   /   IMX477    ·    {len(rows):,} pairs    ·    "
         f"{run['fps']:.3f} fps    ·    {seconds[-1]:.2f} s", 18, anchor='end')
    line(40, 70, right, 70)
    text(40, 111, 'AV1 payload', 22, blue, bold=True)
    text(222, 111, f'Mb/s   ·   Last {window} intervals', 17)
    text(right, 111, f"{run['av1_mbps']:.2f} Mb/s overall     ·     "
         f"{rates[peak]:.2f} peak at {seconds[peak]:.2f} s", 18, ink, 'end', True)
    text(40, 398, 'VMAF', 22, mint, bold=True)
    line(158, 392, 186, 392, '#508c93', 3)
    text(197, 398, 'Per frame')
    line(310, 392, 338, 392, mint, 4)
    text(349, 398, f'{min(30,len(rows))}-frame mean')
    text(right, 398, f"{run['mean_vmaf']:.2f} mean     ·     "
         f"{scores[worst]:.2f} minimum     ·     {sum(v>90 for v in scores)}/{len(rows)} above 90",
         17, ink, 'end', True)

    # One horizontal coordinate for both plots. Include the exact final tick.
    unit = 10**math.floor(math.log10(seconds[-1]/8))
    step = next(v*unit for v in (1, 2, 2.5, 5, 10) if v*unit >= seconds[-1]/9)
    ticks = [j*step for j in range(1+int(seconds[-1]/step)) if j*step < seconds[-1]*.92]
    for t in ticks+[seconds[-1]]:
        x = left+(right-left)*t/seconds[-1]
        for y, bottom in [(144,329), (434,619)]:
            line(x,y,x,bottom)
        text(x,649, f'{t:.2f}' if t==seconds[-1] else f'{t:g}', 15, anchor='middle')
    text((left+right)/2,678,'Elapsed sensor time (s)',16,ink,'middle')

    lo, hi = min(rates[1:]), max(rates[1:])
    pad = max(.08, (hi-lo)*.08)
    bottom = max(0,math.floor((lo-pad)*2)/2)
    upper = math.ceil((hi+pad)*2)/2
    rate_y = axis(144,329,bottom,upper)
    ry = [None]+[rate_y(v) for v in rates[1:]]
    plot(ry, 1, blue, 2.7, window+1, '5 6')
    plot(ry, window, blue, 3.5)
    dot(peak,ry[peak],blue)
    vmaf_y = axis(434,619,min(90,math.floor(min(scores)-.5)),max(100,math.ceil(max(scores))))
    vy = [vmaf_y(v) for v in scores]
    line(left,vmaf_y(90),right,vmaf_y(90),gold,1.7,'7 6')
    plot(vy,0,'#508c93',1.8)
    plot([vmaf_y(v) for v in means],0,mint,3.2)
    dot(worst,vy[worst],mint if scores[worst] > 90 else gold)
    text(40,710,'Dashed blue shows the initial partial window.',15)
    text(right,710,'Dashed amber marks VMAF 90.',15,gold,'end')
    svg.append('</svg>')
    result = '\n'.join(svg)
    if save_to is not None:
        folder = Path(save_to)
        (folder/'timeline.svg').write_text(result)
        samples = [[r.sensor_id,seconds[i],rates[i],r.vmaf,means[i],xs[i],ry[i],vy[i]]
                   for i,r in enumerate(rows)]
        (folder/'timeline.html').write_text(_interactive(result,samples,peak))
    return result


def _interactive(chart, samples, peak):
    """No remote scripts or access to camera files are needed in the browser."""
    return """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SCU200 · AV1 and VMAF</title>
<style>
body{margin:0;background:#060e18;color:#eaf4ff;font:16px system-ui,sans-serif}
main{max-width:1200px;margin:auto;padding:14px}svg{width:100%;display:block;cursor:crosshair}
output{display:flex;gap:10px 22px;justify-content:space-between;flex-wrap:wrap;font-variant-numeric:tabular-nums}
input{width:100%;accent-color:#64e9cd;margin:16px 0}section{padding:16px 3%;background:#142338;border-radius:10px}
span{color:#78c4ff}strong{color:#64e9cd}small{color:#adc1d7}
</style><main>""" + chart.replace('</svg>', '''
<g id="cursor" pointer-events="none"><path d="M0 144V329 M0 434V619" stroke="white" stroke-dasharray="3 4"/>
<circle id="rate" r="5" fill="#78c4ff" stroke="white"/>
<circle id="score" r="5" fill="#64e9cd" stroke="white"/></g></svg>''') + f"""
<section><output></output><input type="range" min="1" max="{len(samples)}" value="{peak+1}" aria-label="Pair number">
<small>Move over either plot or use the slider and arrow keys to inspect a pair. The initial selection marks peak bitrate.</small></section></main>
<script>const rows={json.dumps(samples,allow_nan=False)};
""" + """
const $=s=>document.querySelector(s), slider=$('input'), svg=$('svg');
function show(i){
  const [id,time,rate,score,mean,x,y,z]=rows[i];
  slider.value=i+1;
  $('#cursor').setAttribute('transform','translate('+x+' 0)');
  $('#rate').style.display=y===null?'none':'';
  $('#rate').setAttribute('cy',y??0);
  $('#score').setAttribute('cy',z);
  $('output').innerHTML=`Pair ${i+1} · ID ${id} · ${time.toFixed(3)} s
    <span>AV1 ${rate===null?'—':rate.toFixed(3)+' Mb/s'}</span>
    <strong>VMAF ${score.toFixed(2)}</strong>Last ${Math.min(i+1,30)} · ${mean.toFixed(2)} VMAF`;
}
function pick(e){
  const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
  if(p.y<130 || p.y>640)return;
  let i=0;
  while(i+1<rows.length && p.x>(rows[i][5]+rows[i+1][5])/2)i++;
  show(i);
}
slider.oninput=()=>show(+slider.value-1);
svg.onpointermove=svg.onpointerdown=pick;
show(+slider.value-1);
</script></html>"""
