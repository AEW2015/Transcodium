"""Offline packet, presentation and quality traces. Each point retains its input tick."""
import json
from pathlib import Path
root=Path(__file__).resolve().parent
D=root/'reports'
load=lambda p:json.loads(p.read_text())
clips={}
labels={'board':'FPGA replay','board-extended':'FPGA at three seconds','board-live':'FPGA live','sim':'Codec RTL','extended':'Codec RTL at three seconds','alt':'Codec RTL alternate rates'}
for group,name in labels.items():
    for p in sorted((root/'evidence'/group).glob('*/*/scores.json')):
        if not (p.parent/'score.json').exists():continue
        q=load(p.parent/'score.json')
        s=load(p)
        n=q['frames']
        select=s['selected']
        def values(field):
            out=[None]*n
            for t,x in zip(select,s[field],strict=True):out[t]=round(x,3)
            return out
        data={k:[round(v,4) for v in s[k]] for k in ('held_vmaf','d50_vmaf','held_ssim','d50_ssim','d50_source')}
        data.update({k:values(k) for k in ('service_ms','delay_ms','bytes')})
        data.update(summary=f"{q['kbps']:.1f} kb/s    •    {q['coded']}/{n} coded    •    {q['d50_late']} late    •    {q['d50_unused']} unused    •    {q['d50_blank']} blank",cap=100000/q['fps'])
        clips.setdefault(name,{}).setdefault(p.parent.parent.name,{})[q['scene']+'  '+q['video']]=data
template="""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AV1 frame explorer</title>
<style>body{background:#091523;color:#eff6ff;font:16px system-ui;max-width:1160px;margin:0 auto;padding:18px}h1{font-size:30px;margin:0}header{padding:24px 0 10px}nav{display:flex;flex-wrap:wrap;gap:9px;padding:20px 0}select{padding:9px;color:#eff6ff;border-radius:6px;border:1px solid #6d82a3;background:#102337;font:inherit;max-width:100%}section{background:#102337;border-radius:10px;padding:12px 18px;margin-top:12px}svg{display:block;width:100%;height:auto}text{font-family:monospace;fill:#bcd1ea;font-size:15px}p{line-height:1.5;color:#bcd1ea}.x{color:#59e6c2}.y{color:#ffcf6f}a{color:#87baff}input{width:100%;accent-color:#59e6c2}#inspect{font-variant-numeric:tabular-nums;font-size:17px}b{font-weight:600}</style>
<header><h1>AV1 frame explorer</h1><p>Transcodium · CertusPro-NX · 800 kb/s &nbsp; / &nbsp; <a href="study.html">Study</a> &nbsp; <a href="radar.html">Radars</a></p></header>
<nav><select id="group" aria-label="Experiment"></select><select id="prof" aria-label="Profile"></select><select id="scene" aria-label="Scene"></select></nav>
<b id="summary"></b><section><div id="inspect"></div><input id="tick" type="range" min="0" max="29" value="15" aria-label="Source tick"></section>
<div id="plots"></div>
<p>The horizontal axis counts source pictures from zero in this window. Use the slider or select a point. Blank ticks have a score of zero. Service measures the codec in RTL runs and packet readiness on FPGA runs. Modeled delivery adds backlog and FIFO serialization at 800 kb/s. The dashed lines show 50 ms and the nominal bytes per coded frame. Lower cadence produces intentional gaps in the packet trace. Live ticks are valid dequeues with variable spacing in real time. Missing camera IDs are separate. No radio, decoder or display delay is measured.</p>
<script>
const data=DATA, el=id=>document.getElementById(id), g=el('group'),pr=el('prof'),sc=el('scene'),t=el('tick');
function options(x,obj,want){x.replaceChildren(...Object.keys(obj).map(k=>new Option(k,k))); if(obj[want])x.value=want}
function changeG(){const keys=Object.keys(data[g.value]);options(pr,data[g.value],pr.value||'B-480p30');changeP()}
function changeP(){options(sc,data[g.value][pr.value],sc.value);draw()}
function plot(q,a,b,an,bn,unit,fixed,marker){
 const n=q[a].length, mx=fixed||Math.max(...q[a],...(b?q[b]:[]),marker||0,1)*1.07;
 const x=j=>74+998*j/(n-1),y=v=>136-118*v/mx;
 let body='<section><b class="x">'+an+'</b>'+(b?' &nbsp; <b class="y">'+bn+'</b>':'')+' &nbsp; '+unit+'<svg viewBox="0 0 1100 170" role="img" aria-label="'+an+'">';
 for(let i=0;i<=2;i++){let v=mx*i/2;body+='<path stroke="#365068" d="M74 '+y(v)+' H1072"/><text x="62" y="'+(y(v)+5)+'" text-anchor="end">'+v.toFixed(mx<=1?1:0)+'</text>'}
 for(let i of [0,Math.floor(n/4),Math.floor(n/2),Math.floor(n*3/4),n-1])body+='<text text-anchor="middle" x="'+x(i)+'" y="159">'+i+'</text>';
 if(marker)body+='<path stroke="#f796ad" stroke-dasharray="5 4" d="M74 '+y(marker)+' H1072"/>';
 for(let [k,c] of [[a,'#59e6c2'],[b,'#ffcf6f']]){
 if(!k)continue;
 let pts='',dots='';
 q[k].forEach((v,j)=>{if(v!=null){pts+=x(j)+','+y(v)+' ';dots+='<circle cx="'+x(j)+'" cy="'+y(v)+'" r="2.6" fill="'+c+'"/>'}});
 body+='<polyline points="'+pts+'" fill="none" stroke="'+c+'" stroke-width="2.4"/>'+dots;
 }
 return body+'<path stroke="white" opacity=".8" d="M'+x(+t.value)+' 8 V136"/></svg></section>';
}
function draw(){
 let q=data[g.value][pr.value][sc.value];t.max=q.bytes.length-1;let j=+t.value;
 el('summary').textContent=q.summary;
 const num=(k,unit)=>q[k][j]==null?'—':q[k][j]+unit;
 el('inspect').textContent='Tick '+j+'   /   shown '+(q.d50_source[j]<0?'blank':q.d50_source[j])+'   /   '+num('bytes',' B')+'   /   delivery '+num('delay_ms',' ms')+'   /   deadline VMAF '+q.d50_vmaf[j].toFixed(2);
 el('plots').innerHTML=plot(q,'service_ms','delay_ms','Service','Delivery','ms',0,50)+plot(q,'bytes',null,'Coded picture','','bytes',0,q.cap)+plot(q,'held_vmaf','d50_vmaf','Held','At 50 ms','VMAF',100)+plot(q,'held_ssim','d50_ssim','Held','At 50 ms','SSIM',1);
 document.querySelectorAll('svg').forEach(s=>s.onclick=e=>{let r=s.getBoundingClientRect();t.value=Math.round(((e.clientX-r.left)*1100/r.width-74)*t.max/998);draw()});
}
g.onchange=changeG;pr.onchange=changeP;sc.onchange=draw;t.oninput=draw;options(g,data);changeG()
</script>"""
(D/'frames.html').write_text(template.replace('DATA',json.dumps(clips,separators=(',',':')).replace('<','\\u003c')))
print('Trace records',sum(len(s) for ps in clips.values() for s in ps.values()))
