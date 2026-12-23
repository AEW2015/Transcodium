"""Paired physical results for the two tuned modes, grouped by original scene."""
import json,sys,math,statistics as st
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from C.bench import plot as art
from C.bench.plot import TEAL,NOTE,BOX,BLUE,ORANGE,FG,GRID
OUT=art.D=ROOT/'E/results'
def main():
    pairs=json.loads((OUT/'paired-scenes.json').read_text())
    rows=[]
    for before,after,h in [('boardF-refresh-full','boardH-refresh-full',480),
                           ('boardJ-retest-full','boardK-refresh-full',540)]:
        group=sorted((x for x in pairs if (x['before'],x['after'],x['height'],x['after_height'])==
                      (before,after,h,h)),key=lambda x:x['scene'])
        if not group:return
        assert len(group)==16
        rows.append(group)
    assert [r['video'] for r in rows[0]]==[r['video'] for r in rows[1]]
    w,h=1890,1340
    name='What changes when LAST moves to LPDDR4?'
    a=art.header(w,h,name,'LPDDR4 minus on-chip   /   Same native files   /   Full FPGA replays   /   30 fps   /   Key by picture 90 or at a scene cut')
    for x,c,s in [(55,TEAL,'480p   Motion search     H9/90 vs F9/90'),(665,ORANGE,'540p   Center     K90 vs J90')]:
        a.rect(x,203,29,8,c,4)
        a.txt(x+43,216,s,24,c,fit=523)
    a.txt(1830,216,'First two rows are flight footage',24,NOTE,'end')
    a.rect(47,248,1796,990,BOX,20)
    a.mono(74,291,'SOURCE',21,NOTE)
    for j in range(17):
        y=364+j*51
        if j in [2,16]:a.line(67,y-30,1824,y-30,GRID,2)
        a.txt(74,y+6,rows[0][j]['video'] if j<16 else 'Clip mean',23,FG if j<2 or j==16 else NOTE,fit=283)
    for i,(key,title,unit,digits) in enumerate([('d50_vmaf','VMAF at 50 ms','points',3),
           ('d50_ssim','SSIM at 50 ms','SSIM',4),('p95_ms','Ready p95','ms',2),
           ('delay_p95','Link p95','ms',2)]):
        x=384+i*365
        a.txt(x+165,289,title+(' (ms)' if unit=='ms' else ''),25,FG,'middle')
        vals=[[v['change_'+key] for v in g] for g in rows]
        extent=max(abs(n) for r in vals for n in r) or 10**(-digits)
        base=10**math.floor(math.log10(extent))
        edge=math.ceil(extent/base)*base
        x0=x+114
        for step in (-1,0,1):
            u=x0+105*step
            a.mono(u,321,f'{edge*step:g}',17,NOTE,'middle')
            a.line(u,332,u,1202,GRID,2 if step==0 else 1)
        a.mono(x+328,321,'Δ',18,NOTE,'end')
        for k,c in enumerate((TEAL,ORANGE)):
            z=vals[k]
            for j,v in enumerate(z+[st.mean(z)]):
                y=354+j*51+20*k
                u=x0+105*v/edge
                a.line(x0,y,u,y,c,4)
                a.add(f'<circle cx="{u}" cy="{y}" r="4" fill="{c}"/>')
                precision=digits+1 if j==16 and i<2 else digits
                s=f'{v:+.{precision}f}' if abs(v)>=.5*10**(-precision) else f'{0:.{precision}f}'
                a.mono(x+337,y+6,s,18,c,'end')
    a.txt(60,1287,'Higher scores and shorter times are better. Each column has its own scale. Link time includes serialization and queuing at 800 kb/s.',24,NOTE,fit=1755,bold=False)
    art.export(a,'impact',w,h,name)
if __name__=='__main__':main()
