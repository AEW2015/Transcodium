"""Offline scrubber for the live deadline replay and hardware comparisons."""
import csv,json,sys,shutil
from pathlib import Path
C=Path(__file__).resolve().parents[1]
D=C/'results'
E=C.parent/'evidence'
t=E/'boardD-live1/D-480p30/cam'
get=lambda p:json.loads(p.read_text())
meta=get(t/'encode.json')
trace=get(t/'scores.json')
raw=meta['capture']['raw']
rows=list(csv.DictReader((t/'stream.csv').open()))
ix={k:j for j,k in enumerate(trace['selected'])}
series=[]
for k,x in enumerate(raw):
    j=ix.get(k)
    origin=(x['dequeue_ns']-raw[0]['dequeue_ns'])/1e6
    row=dict(k=k,id=x['frame_id'],ms=round(origin,3),display=trace['d50_source'][k],size=0,ready=None,arrival=None,
             vmaf=round(trace['d50_vmaf'][k],3),ssim=round(trace['d50_ssim'][k],4),key=False)
    if j is not None:
        row.update(size=trace['bytes'][j],ready=round(trace['service_ms'][j],3),arrival=round(trace['delay_ms'][j],3),
                   key=bool(int(rows[j]['key'])),check=rows[j]['last_check128'])
    series.append(row)
assert len(series)==960 and len(ix)==len(rows)
shutil.copyfile(t/'stream.obu',D/'camera-480p30.obu')
shutil.copyfile(t/'stream.csv',D/'camera-packets.csv')
html='''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>CertusPro-NX | Hardware playback</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#091523;color:#eff7fc;font:16px/1.5 system-ui}main{max-width:1430px;margin:auto;padding:28px 4vw}
a{color:#70efd0}header{display:flex;align-items:center;gap:16px;flex-wrap:wrap}header b{color:#71eed0;letter-spacing:.12em;font:700 14px ui-monospace,monospace;margin-right:auto}
h1{font-size:clamp(28px,3vw,42px);line-height:1.1;margin:22px 0 10px}p{color:#bad0e0;margin:10px 0 20px;max-width:100ch}
button{font:inherit;font-weight:600;background:#183047;color:#cee3f6;padding:8px 14px;border:none;border-radius:8px;cursor:pointer}
button[aria-pressed=true]{color:#07251f;background:#64e7c4}button:hover{box-shadow:inset 0 0 0 1px #9baec5}
nav,.line{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:14px}
video{display:block;width:100%;max-height:65vh;background:#07121e;border-radius:10px;border:1px solid #22425a;margin:14px 0}
#stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(138px,1fr));gap:8px}
.stat{border-radius:10px;padding:10px 14px;background:#12273a;font-size:13px;color:#c1d5e3}
.stat strong{display:block;font-size:clamp(16px,1.5vw,23px);color:white;font-variant-numeric:tabular-nums}
input[type=range]{accent-color:#67eacb;flex:1;min-width:120px}
canvas{display:block;width:100%;height:164px;cursor:crosshair;background:#102237;border-radius:10px;margin:10px 0}
footer{border-top:1px solid #34526b;margin-top:20px;padding-top:16px;color:#a1bbce;font-size:14px;overflow-wrap:anywhere}
small{color:#acbfd1}#stamp{font-variant-numeric:tabular-nums}
</style>
<main><header><b>TRANSCODIUM  /  CERTUSPRO-NX  /  800 kb/s AV1</b><a href="report.html">Full report</a><a href="camera-480p30.obu">Camera AV1</a><a href="camera-packets.csv">Packet times</a></header>
<h1>On-chip AV1 in motion</h1><p id="intro"></p>
<nav><button type="button" aria-pressed="true">Live camera</button><button type="button" aria-pressed="false">FPV motion</button><button type="button" aria-pressed="false">A / B / C</button><button type="button" aria-pressed="false">B / C / D</button><button type="button" aria-pressed="false">Keyframe recovery</button></nav>
<video id="film" playsinline controls preload="metadata" poster="camera-D.jpg" src="camera-D.mp4"></video>
<section id="analysis"><div id="stats"></div><canvas width="2048" height="270" aria-label="Ready time and modeled packet arrival at each source frame"></canvas>
<div class="line"><button id="prev" type="button" aria-label="Previous frame">−1</button><input aria-label="Frame" type="range" min="0" max="959" value="0" step="1"><button id="next" type="button" aria-label="Next frame">+1</button><span id="stamp"></span></div>
<p><span style="color:#96bfff">Blue shows measured packet readiness.</span> <span style="color:#60ebc7">Green adds serialized delivery.</span> <span style="color:#ffca76">Gold marks arrivals past 50 ms.</span> Select a point or step through frames. The player runs at 30 fps over validated inputs. Compare C with <a href="camera-inline.mp4">inline logging</a> or <a href="camera-deadline.mp4">buffered logging</a>. Times use the original dequeue timestamps.</p>
<small id="check"></small></section>
<footer>Volatile SRAM · PCIe bench · LFCPNX-100 · D image SHA-256 <span id="digest"></span><br>Local viewing copies. Only the camera view applies the modeled deadline. Exposure, radio overhead, decode and display scanout are outside the measurement.</footer>
</main>
<script>
const rows=DATA_HERE, digest="HASH_HERE", qs=s=>document.querySelector(s);
const vid=qs("video"),slider=qs("input"),chart=qs("canvas"),ctx=chart.getContext("2d");
const desc=[
["camera-D.mp4","camera-D.jpg","First 480p30 capture on design D. The live camera is on the left. The right shows the newest eligible 480p picture from design D at each 50 ms deadline on an ideal 800 kb/s link."],
["pov.mp4","pov-03.jpg","Source, 360p30 and 480p30 on the same input frames. Each of the four pilot-view clips starts with eight seconds from the full hardware run."],
["hardware-comparison.mp4","board-01.jpg","Source and all three 480p30 designs, aligned by frame. A uses intra coding. B and C keep their reconstructed pictures in host and FPGA memory respectively. Each file runs for one second, followed by the shared camera sample."],
["transport.mp4","transport.jpg","The same 16 clips and camera sample aligned by input frame. B stores LAST in host DRAM. C and D keep LAST on the FPGA. D overlaps the PCIe transfers."],
["key-recovery.mp4","recovery.jpg","Simulated loss of picture 9. Each panel uses recorded D hardware packets at one-fifth speed. The receiver holds picture 8 for one tick. A match is measured against that panel’s own intact stream. The requested key at 11 was scheduled in advance."]];
let mode=0,k=0;qs("#digest").textContent=digest;qs("#intro").textContent=desc[0][2];
const buttons=Array.from(document.querySelectorAll("nav button"));
buttons.forEach((b,i)=>b.onclick=()=>{
    if(i===mode)return;
    mode=i;vid.pause();vid.poster=desc[i][1];vid.src=desc[i][0];qs("#intro").textContent=desc[i][2];qs("#analysis").hidden=i!==0;
    buttons.forEach((t,j)=>t.setAttribute("aria-pressed",String(i===j)));if(!mode)show(0);
});
const scale=Math.max(70,Math.ceil(Math.max(...rows.map(r=>r.arrival||0))/10)*10);
const y=v=>245-220*v/scale,x=j=>93+1934*j/959;
function paint(k){
    ctx.clearRect(0,0,2048,270);ctx.font="23px monospace";
    for(let v of [0,25,50,scale]){
        ctx.fillStyle=v===50?"#ffca76":"#a5bfd3";ctx.fillText(v+"ms",11,y(v)+5);
        ctx.fillStyle=v===50?"#9c8053":"#294a64";ctx.fillRect(x(0),y(v),1934,2);
    }
    rows.forEach((r,i)=>{if(!r.size)return;ctx.fillStyle=r.arrival>50?"#ffca76":"#60ebc7";ctx.fillRect(x(i),y(r.arrival),2,Math.max(2,y(r.ready)-y(r.arrival)));ctx.fillStyle="#96bfff";ctx.fillRect(x(i),y(r.ready),2,y(0)-y(r.ready))});
    ctx.fillStyle="#fff";ctx.fillRect(x(k)-1,7,3,252)
}
function show(i){
    k=Math.min(959,Math.max(0,i));let r=rows[k];slider.value=k;
    qs("#stamp").textContent=(k+1)+" / 960";
    const ms=v=>v===null?"—":v.toFixed(2)+" ms";
    const fields=[["Input / shown",k+" / "+(r.display<0?"blank":r.display)],["Packet",r.size?r.size+" B"+(r.key?" · key":""):"skipped"],["Ready",ms(r.ready)],["Modeled arrival",ms(r.arrival)],["50 ms VMAF",r.vmaf.toFixed(2)],["50 ms SSIM",r.ssim.toFixed(3)]];
    qs("#stats").innerHTML=fields.map(([a,b])=>'<div class="stat">'+a+'<strong>'+b+'</strong></div>').join("");
    qs("#check").textContent="Input ID "+r.id+"   /   Dequeue +"+r.ms.toFixed(2)+" ms   /   LAST write check "+(r.check||"—");
    paint(k)
}
function seek(i){vid.pause();show(i);vid.currentTime=(k+.25)/30}
slider.oninput=()=>seek(Number(slider.value));qs("#prev").onclick=()=>seek(k-1);qs("#next").onclick=()=>seek(k+1);
chart.onclick=e=>{let b=chart.getBoundingClientRect();seek(Math.round(((e.clientX-b.left)/b.width*2048-93)*959/1934))};
function update(){let i=Math.min(959,Math.floor(30*vid.currentTime+.0001));if(!mode&&i!==k)show(i);if(!mode&&!vid.paused)requestAnimationFrame(update)}
vid.addEventListener("play",update);vid.addEventListener("seeked",()=>{if(!mode)show(Math.floor(vid.currentTime*30+.0001))});show(0);
</script></html>'''
(D/'viewer.html').write_text(html.replace('DATA_HERE',json.dumps(series,separators=(',',':'))).replace('HASH_HERE',meta['image']))
