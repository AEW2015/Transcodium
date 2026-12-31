"""Build a standalone, offline interactive completion-rate chart."""
import json
from pathlib import Path
rows=json.loads(Path('continuous2070-packets.json').read_bytes())
t=[p['host_ns'] for p in rows]
series=[round(100e9/(t[i]-t[i-100]),6) for i in range(100,len(t))]
Path('throughput.html').write_text('''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>HawkEye R1761 throughput</title>
<style>body{margin:5vw auto;max-width:1000px;padding:0 20px;color:#16364a;background:#f6fafb;font:17px/1.5 system-ui}h1{font-size:clamp(24px,4vw,42px);line-height:1.12;margin:.5em 0}b{color:#006955}svg,input{width:100%}svg{background:white;border-radius:12px}text{font:15px system-ui;fill:#16364a}input{accent-color:#007766}small{color:#426075}output{font-variant-numeric:tabular-nums}</style>
<small>HAWKEYE &nbsp; / &nbsp; R1761 SEED 37 &nbsp; / &nbsp; PCIe Gen3 ×1</small>
<h1>287.14 FPS across two passes</h1>
<p>4K ProRes 422 LT to 1080p HEVC &nbsp; · &nbsp; 2,070 pictures in 7.209 seconds</p>
<svg id="chart" viewBox="0 0 960 385" role="img" aria-label="Rate over the last 100 completion intervals, ranging from 270.89 to 297.30 FPS"></svg>
<label for="frame">Final picture in the window</label>
<input id="frame" type="range" min="101" max="2070" value="2070"><output id="rate"></output>
<p>Each point uses 100 consecutive host completion intervals. The fastest window averaged <b>297.30 FPS</b>. A window can span two clips. The overall capture includes startup and excludes file loading, saving and quality analysis.</p>
<script>
const a='''+json.dumps(series,separators=(',',':'))+''',svg=document.querySelector('svg'),slider=document.querySelector('input'),readout=document.querySelector('output');
const x=i=>66+865*i/2070,y=f=>336-(f-265)*7.6;
let s='';
for(const [start,end,name] of [[0,135,'Cam'],[135,1035,'Animation'],[1035,1170,'Cam'],[1170,2070,'Animation']]){
s+='<rect x="'+x(start)+'" width="'+(x(end)-x(start))+'" y="44" height="292" fill="'+(name=='Cam'?'#e2f4ed':'#f6f9fb')+'"/><text text-anchor="middle" x="'+x((start+end)/2)+'" y="28">'+name+'</text>'}
for(let f=270;f<=300;f+=10)s+='<path d="M66 '+y(f)+'H931" stroke="'+(f==300?'#c0502e':'#ccdfe4')+'" stroke-dasharray="5 3"/><text x="10" y="'+(y(f)+5)+'">'+f+'</text>';
for(const i of [1,500,1000,1500,2070])s+='<text x="'+x(i)+'" y="362" text-anchor="middle">'+i+'</text>';
svg.innerHTML=s+'<polyline points="'+a.map((v,i)=>x(i+101)+','+y(v)).join(' ')+'" fill="none" stroke="#007766" stroke-width="2"/><circle r="5" fill="#133849"/>';
function update(){let n=+slider.value,f=a[n-101],pt=svg.querySelector('circle');pt.setAttribute('cx',x(n));pt.setAttribute('cy',y(f));readout.textContent='Pictures '+(n-100)+'–'+n+' · '+f.toFixed(2)+' FPS'}
slider.oninput=update;update();
</script></html>''')
