"""Regenerate charts with the system Python, after results.py verifies the hardware receipts."""
from pathlib import Path
import json,math,sys,statistics,csv,bisect
from xml.etree import ElementTree as ET
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from C.bench.plot import header,point,polygon,BG,FG,TEAL,BLUE,ORANGE,GRID,NOTE,BOX,INNER,PINK
import C.bench.plot as g
D=ROOT/'improve/results'
g.D=D
VIOLET='#c2b0ff'
def get(s):return json.loads((D/(s+'.json')).read_text())
def picture(stem,preview=False):
    devices=get(stem+'_hardware')
    assert {d['arch'] for d in devices}==set('FH') and len(devices)==2
    art=header(1880,1236,'Two ways to store the reconstructed picture',
        '854 × 480 native I420   /   One previous reference   /   16 × 16 prediction   /   First picture, scene cut or 90-picture key interval')
    icon_file=Path.home()/'.codex/skills/fpga-diagrams/assets/icons.svg'
    defs=icon_file.read_text()
    art.add(defs[defs.index('<defs>'):defs.index('</defs>')+7])
    def chip(x,y,name):
        assert f'id="icon-{name}"' in defs
        scale=.82 if name=='pcie' else 2.80 if name in ('source','forward','quant') else 2.15
        art.add(f'<use xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="#icon-{name}" transform="translate({x} {y}) scale({scale})"/>')
    def box(x,y,w,name,a,b,kind,col):
        art.rect(x,y,w,124,INNER,11)
        chip(x+35,y+34,kind)
        art.txt(x+65,y+43,name,24,col,fit=w-79)
        art.txt(x+18,y+79,a,21,FG,bold=False,fit=w-36)
        art.txt(x+18,y+106,b,20,NOTE,bold=False,fit=w-36)
    def arrow(x,y,z):
        art.line(x,y,z,y,NOTE,3)
        art.path(f'M{z-12} {y-7} l12 7 l-12 7',stroke=NOTE,w=3)
    for j,a in enumerate('FH'):
        item,=[r for r in devices if r['arch']==a]
        fine='fine' in item['route']
        n=15 if fine else 11 if 'stretch' in item['route'] else 9
        y=197+j*474
        col=ORANGE if j else TEAL
        art.rect(48,y,1784,450,BOX,18)
        art.txt(80,y+53,['A   /   On-chip memory only','B   /   External LPDDR4'][j],35,col)
        art.mono(1794,y+51,f'{a}   •   {item["route"]}   •   hot setup {item["setup_hot_ns"]:+.3f} ns',23,NOTE,'end')
        art.rect(389,y+75,1103,267,'#0a1a2a',13)
        art.mono(413,y+108,'CERTUSPRO-NX   /   PCIe DMA 250 MHz      •      CODEC 83⅓ MHz',21,NOTE)
        box(82,y+138,252,'Host input','Native luma filter','Preserve U and V','source',TEAL)
        box(416,y+138,273,'PCIe + FIFO','1,150,976 B in','524,288 B out','pcie',BLUE)
        box(749,y+138,332,'Motion search',f'{n} candidates per block',('Cost per vector + SAD' if not preview else 'Luma SAD and gain gate'),'forward',ORANGE)
        box(1141,y+138,327,'AV1 encoder',('Adaptive bit allocation' if not preview else 'Uniform budget per block'),'Predict and reconstruct','quant',ORANGE)
        box(1546,y+138,252,'Host output','AV1 OBU framing','800 kb/s FIFO model','host',BLUE)
        for lo,hi in [(334,416),(689,749),(1081,1141),(1468,1546)]:arrow(lo,y+201,hi-4)
        art.rect(752,y+290,714,40,'#272343',9)
        art.mono(1109,y+318,('LAST   /   EBR + LRAM   •   read before overwrite' if not j else 'AXI   /   256 bits   •   write and verify'),20,VIOLET,'middle')
        art.path(f'M908 {y+290} v-26 m-7 9 l7 -9 l7 9 M1300 {y+262} v26 m-7 -9 l7 9 l7 -9',stroke=VIOLET,w=2.6)
        if j:
            art.path(f'M1466 {y+310} h88 m-11 -7 l11 7 l-11 7 M1477 {y+303} l-11 7 l11 7',stroke=VIOLET,w=2.5)
            art.mono(1575,y+317,'LPDDR4 × 2 slots',20,VIOLET)
        else:art.mono(1548,y+317,'0 external bytes',21,VIOLET)
        art.mono(80,y+316,'0 host reference bytes',19,NOTE)
        for k,(key,title,cap) in enumerate([('LUT4','LUT4',79872),('FF','Registers',79872),('EBR','EBR',208),('LRAM','LRAM',7),('MULT18','18 × 18',156),('ACC54','ACC54',78)]):
            x=82+k*289
            art.txt(x,y+391,'FF' if key=='FF' else title,21,FG,fit=98)
            art.mono(x+255,y+391,f'{item[key]:,} / {cap:,}',19,col,'end',fit=143)
            art.rect(x,y+407,255,9,GRID,4)
            art.rect(x,y+407,255*item[key]/cap,9,col,4)
    art.txt(55,1198,'Functional paths are schematic. Bars show mapped device use. Each reference occupies 487,424 bytes, including padding and chroma.',22,NOTE,bold=False)
    g.export(art,'architecture',1880,1236,'FPGA signal paths and measured resource use for native AV1 at 30 fps.')
def radar(base='base',final='final'):
    table={s:[r for r in get(s+'_scenes') if r['scope']=='holdout'] for s in (base,final)}
    for a,caption,color in [('F','On-chip memory',TEAL),('H','LPDDR4',ORANGE)]:
        rows=[[r for r in table[s] if r['arch']==a] for s in (base,final)]
        assert all([r['scene'] for r in v]==[f'{j:02}' for j in range(1,17)] for v in rows)
        b=header(2020,1180,caption+' at the 50 ms deadline',
            'Board replay at 30 Hz    /    Frames from 540 onward    /    One spoke per clip    /    Longer radius indicates higher quality')
        for k,(field,title) in enumerate([('d50_vmaf','VMAF'),('d50_neg','VMAF NEG'),('d50_ssim','SSIM')]):
            left=48+k*651;x,y,R=left+310,546,225
            top=1 if k==2 else math.ceil(max(r[f] for rr in table.values() for r in rr for f in ('d50_vmaf','d50_neg'))/10)*10
            b.rect(left,202,620,662,BOX,18)
            b.txt(left+24,256,title,30,FG)
            b.mono(left+593,255,f'0 – {top}',19,NOTE,'end')
            for i in range(16):
                b.line(x,y,*point(i,x,y,R),GRID,1.7)
                b.mono(*point(i,x,y+8,R+28),f'{i+1:02}',21,FG if i>1 else ORANGE,'middle')
            for j in range(1,6):b.path(polygon([point(i,x,y,j*R/5) for i in range(16)]),stroke=GRID,w=1.6)
            for rr,c,w in zip(rows,[BLUE,color],[5,3]):
                p=[point(i,x,y,R*r[field]/top) for i,r in enumerate(rr)]
                b.path(polygon(p),stroke=c,w=w)
                for xx,yy in p:b.rect(xx-4,yy-4,8,8,c,3)
            b.mono(x,837,'Rings   '+'   '.join(f'{j*top/5:g}' for j in range(1,6)),19,NOTE,'middle')
        for i,(title,c) in enumerate([('Previous encoder',BLUE),('Revised encoder',color)]):
            x=64+650*i
            b.line(x,915,x+60,915,c,6);b.txt(x+88,925,title,29,c)
        b.txt(1350,925,'01 and 02 are flight clips',26,ORANGE)
        for i,r in enumerate(rows[0]):
            x,y=53+(i//4)*490,985+(i%4)*43
            b.mono(x,y,r['scene'],21,ORANGE if i<2 else NOTE)
            b.txt(x+48,y,r['name'],23,FG,bold=False,fit=425)
        g.export(b,'radar-'+a,2020,1180,'Deadline-aware quality on the 16 benchmark videos, before and after encoder changes.')
def delta():
    items={k:{(r['arch'],r['scene']):r for r in get(k+'_scenes') if r['scope']=='holdout'} for k in ('base','final')}
    b=header(1810,1200,'Which clips benefit at 50 ms?',
       'Change in deadline VMAF on reserved playback frames   /   Same native sources   /   Positive values favor the revision')
    top=max(1,math.ceil(max(abs(x['d50_vmaf']-items['base'][k]['d50_vmaf']) for k,x in items['final'].items())))
    for j,(a,color,label) in enumerate([('F',TEAL,'On-chip'),('H',ORANGE,'LPDDR4')]):
        left=460+j*666
        b.rect(left,201,635,900,BOX,16)
        b.txt(left+27,254,label,31,color)
        b.mono(left+608,251,'Before     After      Δ',22,NOTE,'end')
        for i in range(16):
            idx=f'{i+1:02}';y=301+i*50;z=left+152
            old=items['base'][a,idx];new=items['final'][a,idx]
            if j==0:
                b.mono(53,y+7,idx,20,ORANGE if i<2 else NOTE)
                b.txt(101,y+7,old['name'],23,FG,fit=327,bold=False)
            v=new['d50_vmaf']-old['d50_vmaf'];c=color if v>=0 else PINK
            b.line(z,y-25,z,y+25,GRID,2)
            b.rect(z+min(0,129*v/top),y-9,max(1,abs(129*v/top)),18,c,3)
            change='0.00' if abs(v)<0.0005 else f'{v:+.3f}' if abs(v)<.005 else f'{v:+.2f}'
            for x,num,ink in [(396,f'{old["d50_vmaf"]:.2f}',NOTE),(505,f'{new["d50_vmaf"]:.2f}',FG),(606,change,c)]:
                b.mono(left+x,y+7,num,22,ink,'end')
    b.txt(55,1158,f'The center line is zero. Bars use the same ±{top} point scale in both columns. The analysis starts at frame 540 of every video.',23,NOTE,bold=False)
    g.export(b,'changes',1810,1200,'VMAF changes on the two FPGA builds for all sixteen reserved video tails.')
def delay():
    records=get('final_sessions')
    times={k:[] for k in ('F','H')}
    for r in records:
        if r['scene']=='cam':continue
        trace=json.loads((D.parent/r['file']/'scores.json').read_text())
        assert len(trace['delay_ms'])==r['frames']
        times[r['arch']].append((r['scene'],trace['delay_ms']))
    quality=get('final_summary')
    b=header(1760,1010,'How much delay can the link absorb?',
        'Revised encoders   /   50 ms deadline   /   Fixed extra delay after the modeled FIFO   /   Lower is better')
    output=[]
    marks=(0,5,9,10,12)
    for i,(scope,name) in enumerate([('flight','Both flights'),('suite','All 16 videos')]):
        left=50+844*i
        x0,y0=left+110,690
        b.rect(left,202,813,686,BOX,20)
        b.txt(left+26,253,name,31,FG)
        for j in range(6):
            b.line(x0,y0-j*75,x0+646,y0-j*75,GRID,1.8)
            b.mono(x0-14,y0-j*75+8,f'{j*20}%',21,NOTE,'end')
            b.line(x0+j*129.2,y0,x0+j*129.2,y0-375,GRID,1.2)
            b.mono(x0+j*129.2,y0+34,f'{3*j} ms',21,NOTE,'middle')
        b.txt(left+26,780,'Late pictures',21,FG)
        for col,ms in enumerate(marks):
            b.mono(x0+132+col*123,780,f'+{ms} ms',20,NOTE,'middle')
        for j,(a,label,color) in enumerate([('F','On-chip',TEAL),('H','LPDDR4',ORANGE)]):
            r=next(r for r in quality if r['arch']==a and r['scope']=='full_'+scope)
            v=sorted(t for idx,z in times[a] if scope=='suite' or idx in ('01','02') for t in z)
            assert len(v)==r['packets']
            b.mono(left+26,822+40*j,label,22,color)
            b.mono(left+780,253,f'{len(v):,} pictures',22,NOTE,'end')
            points=[]
            for k in range(151):
                ms=k/10
                late=len(v)-bisect.bisect_right(v,50-ms)
                output.append(dict(scope=scope,arch=a,extra_ms=ms,pictures=len(v),late=late,late_pct=100*late/len(v)))
                points.append((x0+ms*646/15,y0-late*375/len(v)))
                if ms in (0,3,5):assert late==r[{0:'late',3:'after3',5:'after5'}[ms]]
                if ms in marks:
                    b.mono(x0+132+marks.index(ms)*123,822+40*j,f'{late:,}',22,color,'middle')
            b.path('M'+' L'.join(f'{x:.1f} {y:.1f}' for x,y in points),stroke=color,w=4)
    b.txt(54,949,'Percent late uses recorded picture timestamps. Extra delay models a fixed cost such as receiver processing.',23,NOTE,bold=False)
    g.export(b,'delay',1760,1010,'Share of pictures arriving late at each added latency from zero to fifteen milliseconds.')
    with (D/'delay.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(output[0]))
        w.writeheader();w.writerows(output)
def motion():
    measurements=get('comparison')
    order={'host':9,'wide':11,'fine':15}
    best=set((D/'selection.txt').read_text().split())
    flights={v['experiment']:v for v in measurements if v['scope']=='holdout_flight'}
    full={v['experiment']:v for v in measurements if v['scope']=='full_suite'}
    keys=sorted(flights,key=lambda s:(s[-1],order[s[:-1]]))
    assert sorted(full)==sorted(flights) and best<=set(keys)
    lo=math.floor(min(r['d50_vmaf'] for r in flights.values()))-1
    hi=math.ceil(max(23,*[r['new_display'] for r in flights.values()]))+1
    W,H=1860,485+len(keys)*92
    b=header(W,H,'How much does each motion search buy?',
        'Physical board runs   /   Deadline VMAF on two reserved flight segments   /   Display delay and misses over all 14,850 pictures')
    colors=[FG,BLUE,TEAL]
    for x,c,k in zip((57,442,837),colors,('AV1 reconstruction','Previous display filter','New display filter')):
        b.rect(x,211,19,19,c,4)
        b.txt(x+32,230,k,24,c)
    b.txt(1798,230,'★   Selected for comparison',23,ORANGE,'end')
    b.rect(44,267,W-88,H-399,BOX,12)
    start=401;end=962
    def X(v):return start+(v-lo)*(end-start)/(hi-lo)
    for i in range(lo,hi+1):
        x=X(i)
        b.line(x,337,x,H-150,GRID,2)
        b.mono(x,318,str(i),21,NOTE,'middle')
    for x,txt in [(74,'Store'),(244,'Vectors'),(1039,'AV1'),(1167,'Old'),(1297,'New'),(1425,'p95 ms'),(1570,'Late'),(1710,'Late +5')]:
        b.txt(x,318,txt,22,NOTE,'middle' if x>400 else 'start')
    for j,k in enumerate(keys):
        r=flights[k];f=full[k]
        y=389+j*92
        if j and k[-1]!=keys[j-1][-1]:b.line(70,y-46,1780,y-46,NOTE,2)
        label='On-chip' if k[-1]=='F' else 'LPDDR4'
        b.txt(74,y+8,label,25,FG)
        b.mono(286,y+8,str(order[k[:-1]]),25,FG,'end')
        if k in best:b.txt(325,y+9,'★',26,ORANGE)
        values=[r[a] for a in ('d50_vmaf','old_display','new_display')]
        b.line(X(min(values)),y,X(max(values)),y,NOTE,4)
        for t,(x,col,v) in enumerate(zip((1039,1167,1297),colors,values)):
            b.rect(X(v)-8,y-8,16,16,col,3)
            b.mono(x,y+8,f'{v:.2f}',25,col,'middle')
        b.mono(1425,y+8,f'{f["display_p95"]:.2f}',25,FG,'middle')
        for x,key in ((1570,'display_late'),(1710,'display_late_plus5')):
            b.mono(x,y+8,str(f[key]),25,PINK if f[key] else NOTE,'middle')
    b.txt(57,H-77,'Each row uses identical encoded packets for all three scores. VMAF uses a 50 ms deadline. The horizontal axis is enlarged.',23,NOTE,bold=False)
    b.txt(57,H-38,'Timing includes the new filter and ideal AV1 serialization. Late +5 adds 5 ms. Camera, decoder, radio overhead and scanout are excluded.',23,NOTE,bold=False)
    g.export(b,'motion',W,H,'Reserved deadline VMAF before and after receiver filtering on each motion search, with full suite display timing.')
if __name__=='__main__':picture('final');radar();delta();delay();motion()
