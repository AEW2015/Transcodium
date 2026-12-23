"""Offline SVG, PDF, PNG and interactive clip radars on a shared VMAF scale."""
import csv, sys, json, math, statistics, tempfile, os, html
from pathlib import Path
sys.path.insert(0,str(Path.home()/'.codex/skills/fpga-diagrams/scripts'))
from art import Art,render
D=Path(__file__).resolve().parent/'reports'
BG='#091523'; PANEL='#102337'; TEXT='#eef7fc'; NOTE='#a6bed2'; GRID='#3b5368'
COLORS=['#59e6c2','#ffcf6f','#87baff','#f796ad','#b6a1fc']
LABELS=['POV motion','Aerial detail','Complex motion','Screen content']
HEIGHTS=[360,480,540,720,1080]
rows=list(csv.DictReader((D/'scenes.csv').open()))
clips={int(r['scene']):r['video'] for r in rows if r['scene']!='cam'}
def get(group,h,a,r=30):
    res=sorted([x for x in rows if x['arch']==a and x['group']==group and x['scene']!='cam' and int(x['height'])==h and int(x['fps'])==r],key=lambda x:x['scene'])
    assert len(res)==16
    return res
def emit(art,stem,w,h):
    with tempfile.TemporaryDirectory(dir=D) as t:
        render(art,Path(t)/stem,w,h,'Transcodium • 800 kb/s',stem)
        for p in Path(t).iterdir(): p.replace(D/p.name)
def point(k,x,y,r):
    angle=(k+.5)*math.pi/8-math.pi/2
    return x+r*math.cos(angle),y+r*math.sin(angle)
def polygon(pts):
    return 'M'+' L'.join(f'{x:.3f} {y:.3f}' for x,y in pts)+' Z'
def radar(group,field,subtitle,stem,linear=False):
    w=1800;h=1260;art=Art()
    art.rect(0,0,w,h,BG)
    art.mono(54,55,'TRANSCODIUM   /   CERTUSPRO-NX     •     AV1     /     800 kb/s     •     30 fps',23,COLORS[0])
    art.txt(54,116,subtitle,44,TEXT)
    label='Measured FPGA packets' if group=='board' else 'RTL simulation'
    art.txt(54,164,label+'   ·   First second of each clip   ·   Common 1080p reference   ·   '+('Linear radius' if linear else 'Square-root radius expands low scores'),24,NOTE,bold=False)
    for col,a in enumerate('AB'):
        left=50+col*860; x=left+420; y=580; R=260
        art.rect(left,202,840,716,PANEL,22)
        art.txt(left+36,252,'A    On-chip only' if not col else 'B    External reference',32)
        art.mono(left+804,251,'VMAF  /  100',20,NOTE,'end')
        def radius(v):return R*(v/100 if linear else math.sqrt(v/100))
        for k in range(16):
            xx,yy=point(k,x,y,R)
            art.line(x,y,xx,yy,GRID,1.5)
            art.mono(*point(k,x,y+7,R+26),f'{k+1:02d}',20,TEXT,'middle')
        for q in range(4):
            xx,yy=point(4*q-.5,x,y,R+12)
            art.line(x,y,xx,yy,'#62798f',1.7)
        for v in ([20,40,60,80,100] if linear else [4,16,36,64,100]):
            art.path(polygon([point(k,x,y,radius(v)) for k in range(16)]),stroke=GRID,w=2)
            art.mono(x+6,y-radius(v)*.98+5,str(v),16,NOTE)
        for j in reversed(range(len(HEIGHTS))):
            vals=[float(r[field]) for r in get(group,HEIGHTS[j],a)]
            arr=[point(k,x,y,radius(v)) for k,v in enumerate(vals)]
            c=COLORS[j]
            art.add(f'<g class="curve level{j}">')
            art.path(polygon(arr),stroke=c,w=3.2)
            for k,((u,v),score) in enumerate(zip(arr,vals)):
                art.add(f'<circle cx="{u}" cy="{v}" r="4.5" stroke="{BG}" stroke-width="1.2" fill="{c}"><title>{html.escape(clips[k+1])} · {HEIGHTS[j]}p · {score:.2f}</title></circle>')
            tx=left+38+155*j
            art.mono(tx,894,f'{HEIGHTS[j]}p {statistics.mean(vals):.1f}',20,c)
            art.end()
    for g,title in enumerate(LABELS):
        x=54+430*g
        art.txt(x,979,title,25,COLORS[g])
        for j in range(4):
            k=4*g+j+1
            art.mono(x,1023+38*j,f'{k:02d}',20,NOTE)
            art.txt(x+47,1023+38*j,clips[k],22,TEXT,bold=False,fit=355)
    art.line(54,1173,1745,1173,GRID)
    art.txt(54,1221,'Legend values are equal-scene means. Read along a spoke to compare the same video. Camera results are separate.',23,NOTE,bold=False)
    if not linear:emit(art,stem,w,h)
    return f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{subtitle}">'+''.join(art.parts)+'</svg>'
def table(g,field):
    parts=['<table><thead><tr><th>Scene</th>'+''.join(f'<th>{a} {h}p</th>' for a in 'AB' for h in HEIGHTS)+'</tr></thead><tbody>']
    vectors=[get(g,h,a) for a in 'AB' for h in HEIGHTS]
    for j in range(16):
        vals=[float(v[j][field]) for v in vectors]
        parts.append(f'<tr><td>{j+1:02d}　{html.escape(clips[j+1])}</td>'+''.join(f'<td class="level{k%5}" title="{v[j]["kbps"]} kb/s">'+('<strong>' if x==max(vals) else '')+f'{x:.2f}'+('</strong>' if x==max(vals) else '')+'</td>' for k,(v,x) in enumerate(zip(vectors,vals)))+'</tr>')
    return ''.join(parts)+'</tbody></table>'
def main():
    options=[('sim','held_vmaf','Picture quality at source time','quality'),('sim','path_vmaf','Quality at 50 ms with simulated PCIe transfers','delivery')]
    if sum(x['group']=='board' and x['fps']=='30' and x['scene']!='cam' for x in rows)==160:
        options[0:0]=[('board','held_vmaf','FPGA picture quality at source time','fpga-quality'),('board','d50_vmaf','FPGA quality at a 50 ms delivery deadline','fpga-delivery')]
    body=[];buttons=[]
    for i,(g,f,t,stem) in enumerate(options):
        buttons.append(f'<option value="{i}">{t}</option>')
        views=''.join(f'<div class="view v{int(lin)}">{radar(g,f,t,stem,lin)}</div>' for lin in [False,True])
        body.append(f'<section id="page{i}">{views}<p>Scores use VMAF v0.6.1. Hover over a point to see the scene score, or a table cell to see native bitrate. Bold marks the highest score in that row.</p>'+table(g,f)+'</section>')
    controls=''.join(f'<label style="color:{COLORS[i]}"><input class="height" type="checkbox" checked>{h}p</label>' for i,h in enumerate(HEIGHTS))
    doc='''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>AV1 • 800 kb/s radar comparison</title>
<style>body{background:#091523;color:#eef7fc;font:16px system-ui;max-width:1420px;margin:auto;padding:18px}header{background:#142a3f;display:flex;align-items:center;gap:18px;flex-wrap:wrap;padding:16px;border-radius:12px}select{font:inherit;background:#0a1624;border:1px solid #66829b;padding:.6em;color:inherit;max-width:100%}label,select,input{cursor:pointer}label{white-space:nowrap}input{accent-color:#59e6c2}section{overflow:auto}svg{width:100%;min-width:740px}table{border-collapse:collapse;width:100%;white-space:nowrap;text-align:right;font-variant-numeric:tabular-nums}th,td{padding:.65em .6em;border-bottom:1px solid #233d54}td:first-child,th:first-child{text-align:left}strong{color:#59e6c2}p{line-height:1.6;color:#b3cbdf}circle:hover{stroke:white;stroke-width:5}tr:hover{background:#142a3f}</style>'''
    doc+='<header><select id="sel">'+''.join(buttons)+'</select><label><input id="radius" type=checkbox>Linear scale</label>'+controls+'</header>'+''.join(body)
    doc+='''<p>The deadline view serializes complete AV1 packets on an ideal 800 kb/s link. A stale display holds the last available frame. Blank displays score zero. Exposure, receiver decode, radio overhead and display scanout are excluded. The PCIe simulation uses mean transaction times from short RTL tests. These are modeled deadlines.</p>
<script>function refresh(){document.querySelectorAll('section').forEach((x,i)=>x.hidden=+sel.value!==i);document.querySelectorAll('.view').forEach(x=>x.hidden=x.classList.contains('v1')!==radius.checked);document.querySelectorAll('.height').forEach((q,i)=>document.querySelectorAll('.level'+i).forEach(el=>el.style.opacity=q.checked?1:0.06))}document.onchange=refresh;refresh()</script>'''
    (D/'radar.html').write_text(doc)
if __name__=='__main__':main()
