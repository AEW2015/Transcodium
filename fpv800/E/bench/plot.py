"""Comparative deadline radar plots on the same 16 scene axes."""
from pathlib import Path
import sys,math,json,html,statistics
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
import C.bench.plot as art
from C.bench.plot import BG,FG,TEAL,BLUE,ORANGE,GRID,NOTE,PINK,BOX,header,point,polygon
OUT=ROOT/'E/results';art.D=OUT
data=json.loads((OUT/'scenes.json').read_text())
pairs={(p['group'],p['arch'],p['height']) for p in json.loads((OUT/'profiles.json').read_text())}
def layer(a,h,tail='',label=None,sim=False,shared=True):
    g=('rtl'+a+('-shared' if shared else '')) if sim else ('board'+('' if a=='A' else a)+tail)
    return g,a,h,label or a+' '+str(h)+'p'
def draw(name,title,description,spec):
    selection=[x for x in spec if x[:3] in pairs][:4]
    if len(selection)<2:return
    area=header(1800,1290,title,description)
    for k,(field,caption,den,ticks) in enumerate([('d50_vmaf','VMAF',100,[4,16,36,64,100]),('d50_ssim','SSIM',1,[.2,.4,.6,.8,1])]):
        left=50+860*k; x,y,R=left+420,566,242
        area.rect(left,198,840,754,BOX,22)
        area.txt(left+36,248,caption,34,FG)
        area.mono(left+800,246,'50 ms   /   '+('√ radius' if not k else 'linear radius'),21,NOTE,'end')
        def radius(v):return R*(math.sqrt(max(0.,v)/100) if not k else max(0.,v))
        for j in range(16):
            area.line(x,y,*point(j,x,y,R),GRID,1.6)
            area.mono(*point(j,x,y+7,R+26),f'{j+1:02d}',20,FG,'middle')
        for score in ticks:
            r=radius(score)
            area.path(polygon([point(j,x,y,r) for j in range(16)]),stroke=GRID,w=2)
            area.mono(x+4,y-r*.98-3,str(score),16,NOTE)
        for idx,(group,a,h,label) in enumerate(selection):
            color=[BLUE,ORANGE,TEAL,PINK][idx]
            batch=sorted((v for v in data if v['group']==group and v['arch']==a and v['height']==h and v['scene']!='cam'),key=lambda v:v['scene'])
            assert len(batch)==16
            scores=[b[field] for b in batch]
            pts=[point(j,x,y,radius(v)) for j,v in enumerate(scores)]
            dash=['','13,6','6,4','2,6'][idx]
            area.add(f'<path d="{polygon(pts)}" fill="none" stroke="{color}" stroke-width="{5.5-.8*idx}" stroke-linejoin="round" stroke-linecap="round" stroke-dasharray="{dash or "none"}"/>')
            for (u,v),b in zip(pts,batch):
                area.add(f'<circle cx="{u}" cy="{v}" r="{8.3-1.7*idx}" fill="{color}" stroke="{BOX}" stroke-width="1"><title>{html.escape(b["video"])} · {html.escape(label)} · {b[field]:.4f}</title></circle>')
            cx=left+42+(idx%2)*400;cy=881+40*(idx//2)
            area.line(cx,cy-8,cx+29,cy-8,color,5)
            area.txt(cx+39,cy,label,23,color,fit=224)
            mean=statistics.mean(scores)
            area.mono(cx+353,cy,(f'{mean:.2f}' if not k else f'{mean:.4f}'),22,color,'end')
    for g,tag in enumerate(['POV motion','Aerial detail','Complex motion','Screen content']):
        x=54+430*g
        area.txt(x,1001,tag,25,[TEAL,ORANGE,BLUE,PINK][g])
        for j in range(4):
            i=g*4+j
            area.mono(x,1043+38*j,f'{i+1:02d}',20,NOTE)
            area.txt(x+45,1043+38*j,batch[i]['video'],22,FG,bold=False,fit=352)
    area.line(54,1197,1745,1197,GRID)
    area.txt(54,1247,'Each label shows the mean across 16 clips. Late frames hold the last available picture. All scores use the 1080p30 source and an 800 kb/s FIFO.',23,NOTE,bold=False,fit=1690)
    art.export(area,name,1800,1290,title)
def fields():
    title='Motion and skip decisions in one flight frame'
    a=header(1810,845,title,'Bando   /   Frame 16 of 30   ·   Reconstructed 16 × 16 block decisions decoded from three 480p FPGA packet streams')
    dirs=[(0,0),(0,-1),(0,1),(-1,0),(1,0),(-1,-1),(-1,1),(1,-1),(1,1)]
    grids=json.loads((OUT/'field.json').read_text())
    for k,(g,label) in enumerate(zip(grids,['E   Center','F   Motion','F9   Selective motion'],strict=True)):
        assert len(g)==30 and all(len(r)==54 for r in g)
        left=42+580*k
        a.rect(left,209,564,450,BOX,18)
        a.txt(left+18,260,label,28,FG)
        moved=skip=0
        for j,row in enumerate(g):
            for i,b in enumerate(row):
                assert b&32
                v=b&15;dy,dx=dirs[v]
                x=left+12+10*i;y=286+10*j
                a.rect(x,y,9.6,9.6,ORANGE if b&16 else TEAL if v else '#42658a')
                skip+=int(bool(b&16))
                if v:
                    moved+=1
                    a.add(f'<path transform="translate({x+4.8} {y+4.8}) rotate({round(math.degrees(math.atan2(dy,dx)))})" d="M-3 0 L3 0 L0 -3 M3 0 L0 3" stroke="{BG}" stroke-width="1.3" fill="none"/>')
        a.mono(left+18,632,f'{moved} displaced  /  {skip} skipped',22,NOTE)
    for j,(color,name) in enumerate([('#42658a','Same position'),(TEAL,'Displaced'),(ORANGE,'No residual')]):
        a.rect(54+330*j,705,26,26,color,4)
        a.txt(96+330*j,726,name,22,FG)
    a.txt(1752,726,'Arrows point into the previous picture.',23,NOTE,'end')
    a.txt(54,791,'Each grid has 1,620 blocks touching the visible area. A displaced block can also skip the residual. The last column straddles the crop edge.',23,FG,bold=False,fit=1700)
    art.export(a,'field',1810,845,title)
if __name__=='__main__':
    if (OUT/'field.json').exists():fields()
    draw('reference','Piloting quality across all 16 videos','Original C hardware   ·   Internal RAM   ·   Full playbacks   ·   14,850 frames at each size', [layer('C',h,'-full',str(h)+'p') for h in (360,480)])
    draw('onchip','Internal memory at 480p30','FPGA measurements   ·   First 30 frames of every video   ·   Native input   ·   Camera excluded',
         [layer(a,480,label=l) for a,l in [('A','Intra'),('D','LAST'),('E','LAST + skip'),('F','Motion + skip')]])
    if any(('board'+a,a,480) in pairs for a in 'GHK'):draw('architecture','Reference memory and motion at 480p30','FPGA measurements   ·   First 30 frames of every video   ·   Native input   ·   Camera excluded',
         [layer(a,480,label=l) for a,l in [('E','On chip'),('K','LPDDR4'),('F','On chip + motion'),('H','LPDDR4 + motion'),('G','LPDDR4 G')]])
    draw('resolution','Native resolution and the 50 ms deadline','LPDDR4 interface simulation   ·   First 30 frames   ·   Cycle model with AXI stalls   ·   No physical memory timing',
         [layer('K' if ('rtlK-shared','K',480) in pairs or h!=480 else 'G',h,label=str(h)+'p',sim=True) for h in (480,540,720,1080)])
    draw('model','LPDDR4 with and without motion search','Full requester simulation   ·   480p30   ·   First 30 frames   ·   Shared 83⅓ MHz codec and AXI clocks',
         [layer(a,480,label=l,sim=True) for a,l in [('G','LAST + skip'),('H','Motion + skip')]])

    draw('internal-sizes','On-chip LAST at native input sizes','FPGA measurements   ·   First 30 pictures of every clip   ·   All designs keep their reference inside the FPGA',
         [layer(a,h,label=a+'  '+str(h)+'p') for a,h in [('E',360),('E',480),('J',540)]])
    draw('external-sizes','On-board LPDDR4 at native input sizes','FPGA measurements   ·   First 30 pictures of every clip   ·   K   ·   Same-position prediction',
         [layer('K',h,label=str(h)+'p') for h in (480,540,720,1080)])
    draw('external-pilot','LPDDR4 options for the pilot stream','FPGA measurements   ·   First 30 pictures of every clip   ·   30 fps   ·   Native input',
         [layer('K',h,label='K   '+str(h)+'p') for h in (360,480,540)]+[layer('H',480,label='H   480p motion')])
    if ('boardK-refresh-full','K',540) in pairs and ('boardH-refresh-full','H',480) in pairs:
        draw('stores','Reference memory on the full flight and test suite','Physical FPGA   ·   14,850 pictures per profile   ·   Refresh at 90 frames or a cut   ·   Both 480p designs use motion',
             [layer('F',480,'-refresh-full','480p   On chip'),layer('H',480,'-refresh-full','480p   LPDDR4'),
              layer('J',540,'-retest-full','540p   On chip'),layer('K',540,'-refresh-full','540p   LPDDR4')])
    draw('finalists','Full non-looping playbacks','Physical FPGA measurements   ·   14,850 pictures per profile   ·   No simulated encodes',
         [layer(a,h,'-full',l) for a,h,l in [('E',480,'E   480p'),('J',540,'J   540p'),('F',480,'F   480p motion'),('K',540,'K   540p LPDDR4'),('H',480,'H   480p motion'),('C',480,'C   480p')]])
    draw('cadence','Keyframe intervals at 30 fps','On-chip FPGA   ·   14,850 pictures per profile   ·   90-picture interval includes scene changes',
         [layer(a,h,t,str(h)+'p   '+l) for a,h in [('E',480),('J',540)] for t,l in [('-full','30'),('-retest-full','90 + cuts')]])
    draw('tuning','Motion threshold and keyframe spacing','FPGA   ·   480p30   ·   Full playbacks   ·   Gain code 9 selected from the one-second trials',
         [layer('E',480,'-retest-full','E90   Center'),layer('F',480,'-full','F   Default'),
          layer('F',480,'-tuned-full','F9   Tuned'),layer('F',480,'-refresh-full','F9/90   Tuned')])
