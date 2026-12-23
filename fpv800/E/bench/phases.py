"""Compare complete FPGA runs at identical source offsets in each second."""
import csv,json,statistics,math,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from C.bench.plot import header,export,TEAL,BLUE,ORANGE,PINK,BOX,GRID,NOTE,FG
import C.bench.plot as art
OUT=art.D=ROOT/'E/results'
records=json.loads((OUT/'scenes.json').read_text())
specs=[
 ('boardE-full',480,'E   480p',BLUE),
 ('boardE-retest-full',480,'E90   480p',ORANGE),
 ('boardF-full',480,'F   480p',PINK),
 ('boardJ-full',540,'J   540p',TEAL),
 ('boardJ-retest-full',540,'J90   540p',TEAL),
 ('boardF-tuned-full',480,'F9   480p',PINK),
 ('boardF-refresh-full',480,'F9/90   480p',PINK),
 ('boardK-full',480,'K   480p',TEAL),
 ('boardK-full',540,'K   540p',TEAL),
 ('boardH-full',480,'H   480p',TEAL),
 ('boardK-refresh-full',480,'K90   480p',TEAL),
 ('boardK-refresh-full',540,'K90   540p',TEAL),
 ('boardH-tuned-full',480,'H9   480p',PINK),
 ('boardH-refresh-full',480,'H9/90   480p',PINK)]
def build():
    rows=[];source={}
    for g,h,label,color in specs:
        files=sorted((v for v in records if v['group']==g and v['height']==h and v['scene']!='cam'),key=lambda v:v['scene'])
        if not files:continue
        assert len(files)==16 and sum(v['frames'] for v in files)==14850
        series=[]
        for v in files:
            folder=ROOT/'evidence'/g/f"{v['arch']}-{h}p30"/v['scene']
            s=json.loads((folder/'scores.json').read_text())
            s['key']=[int(r['key']) for r in csv.DictReader((folder/'stream.csv').open())]
            s['late']=[int(t>50.) for t in s['delay_ms']]
            assert len(s['key'])==v['frames'] and s['selected']==list(range(v['frames']))
            assert source.setdefault(v['scene'],v['src_sha256'])==v['src_sha256']
            if not g.endswith(('-refresh-full','-retest-full')):assert [i for i,x in enumerate(s['key']) if x]==list(range(0,v['frames'],30))
            series.append(s)
        for kind,selection in [('All',series),('POV',series[:4])]:
            for p in range(30):
                r=dict(group=g,height=h,design=label,subset=kind,offset=p,frames=sum(len(s['selected'][p::30]) for s in selection))
                for k in ['key','late']:r[k]=sum(sum(s[k][p::30]) for s in selection)
                for k in ['bytes','service_ms','delay_ms','held_vmaf','held_ssim','d50_vmaf','d50_ssim']:
                    r[k]=statistics.mean(statistics.mean(s[k][p::30]) for s in selection)
                rows.append(r)
    with (OUT/'phase.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader();w.writerows(rows)
    (OUT/'phase.json').write_text(json.dumps(rows,indent=1)+'\n')
    return rows
def chart(rows):
    shown=[(label,c) for _,_,label,c in specs[:4] if any(r['design']==label for r in rows)]
    if len(shown)<2:return
    title='What happens at each one-second refresh'
    a=header(1740,940,title,'FPGA   /   Complete non-looping videos   ·   30 Hz display   ·   Every point averages the same source positions across builds')
    for i,(label,c) in enumerate(shown):
        x=72+385*i
        a.line(x,222,x+55,222,c,5)
        a.txt(x+72,231,label,26,c)
    for j,(kind,cap) in enumerate([('All','All 16 videos'),('POV','Four piloting videos')]):
        left=48+830*j
        a.rect(left,268,812,502,BOX,18)
        a.txt(left+26,315,cap,26,FG)
        a.mono(left+775,315,'VMAF   /   50 ms',21,NOTE,'end')
        sample=[r for r in rows if r['subset']==kind and any(label==r['design'] for label,c in shown)]
        top=4*math.ceil(max(r['d50_vmaf'] for r in sample)/4)
        X=lambda p:left+77+p*690/29
        Y=lambda v:685-323*v/top
        for k in range(5):
            v=k*top/4
            a.line(X(0),Y(v),X(29),Y(v),GRID,1.5)
            a.mono(left+61,Y(v)+6,str(int(v)),19,NOTE,'end')
        for k in [0,5,10,15,20,25,29]:
            a.mono(X(k),720,str(k),19,NOTE,'middle')
        for j2,(label,c) in enumerate(shown):
            pts=[(X(r['offset']),Y(r['d50_vmaf'])) for r in sample if r['design']==label]
            assert len(pts)==30
            shape='M'+' L'.join(f'{x:.1f} {y:.1f}' for x,y in pts)
            dash=['none','14 6','5 5','2 5'][j2]
            a.add(f'<path d="{shape}" stroke="{c}" stroke-width="4" stroke-dasharray="{dash}" stroke-linecap="round" fill="none"/>')
        a.mono(left+420,751,'Frame within the source second',18,NOTE,'middle')
    a.txt(55,827,'Frame 0 is an independent key for E, F and J. The E90 curve uses the same source ticks with a longer interval and a cut detector.',23,FG,bold=False,fit=1625)
    a.txt(55,871,'Each clip has equal weight. The quality dip shows how the constrained key packet affects the displayed picture.',23,NOTE,bold=False,fit=1625)
    export(a,'keyframes',1740,940,title)
if __name__=='__main__':chart(build())
