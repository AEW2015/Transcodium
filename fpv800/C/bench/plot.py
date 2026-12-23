"""Portable diagrams rendered from the actual map and measured scene files."""
import sys,tempfile,math,json,csv,statistics,html
from pathlib import Path
C=Path(__file__).resolve().parents[1]; D=C/'results'
sys.path.insert(0,str(Path.home()/'.codex/skills/fpga-diagrams/scripts'))
from art import Art,render
BG='#091523'; FG='#f1f6fa'; TEAL='#60ebc7'; ORANGE='#ffca76'; PINK='#ff9fb8'; BLUE='#94bdff'
NOTE='#b0c6d9'; GRID='#37536a'; BOX='#10263b'; INNER='#1c384e'
def export(art,name,w,h,desc):
    with tempfile.TemporaryDirectory(dir=D) as t:
        render(art,Path(t)/name,w,h,'Transcodium   /   CertusPro-NX',desc)
        for p in Path(t).iterdir():p.replace(D/p.name)
def header(w,h,title,subtitle):
    a=Art()
    a.rect(0,0,w,h,BG)
    a.mono(56,58,'TRANSCODIUM     /     LFCPNX-100     /     AV1 AT 800 kb/s     /     30 fps',22,TEAL)
    a.txt(56,118,title,44,FG,fit=w-110)
    a.txt(56,162,subtitle,24,NOTE,bold=False,fit=w-110)
    return a

def architecture():
    m=json.loads((C/'implementation.json').read_text())
    use=m['map']['resources'];last=m['hierarchy']['last_ram_cells']
    name='One reconstructed picture stays on the FPGA'
    a=header(1800,1080,name,'C   /   Native 640 × 360 or 854 × 480 I420 input   ·   Q160   ·   One key per second   ·   Collocated inter prediction')
    def arrow(d,x,y,angle=0,c=NOTE):
        a.path(d,stroke=c,w=4)
        a.add(f'<path transform="translate({x} {y}) rotate({angle})" d="M0 0 L-16 -9 L-16 9 Z" fill="{c}"/>')
    def box(x,y,w,title,s1,s2,color=FG,bg=INNER):
        a.rect(x,y,w,133,bg,15)
        a.txt(x+20,y+39,title,26,color,fit=w-40)
        a.txt(x+20,y+77,s1,22,FG,bold=False,fit=w-40)
        a.txt(x+20,y+109,s2,22,NOTE,bold=False,fit=w-40)
    a.rect(342,209,1120,582,BOX,25)
    a.mono(372,257,'CERTUSPRO-NX   /   FPGA',23,TEAL)
    a.mono(1432,257,'DMA   250 MHz     •     CODEC   83.33 MHz',21,NOTE,'end')
    box(54,305,236,'Host source','Native planar input','Morton block order',BLUE)
    box(370,305,267,'PCIe + FIFO','One request / frame','Fixed DMA padding')
    box(701,305,343,'AV1 encoder','16 × 16 prediction + DCT','Reconstruct each block',TEAL)
    box(1110,305,324,'Tile + status','AV1 entropy payload','16-byte write check')
    box(1513,305,233,'Host output','Wrap AV1 OBUs','Measure packets',BLUE)
    for x,z in [(290,370),(637,701),(1044,1110),(1434,1513)]:arrow(f'M{x} 370 H{z-6}',z-4,370)
    a.rect(370,535,1064,226,'#133743',18)
    a.mono(395,578,'LAST    /    IN-PLACE REFERENCE    •    17 × 128 BITS PER BLOCK',21,TEAL)
    box(395,599,442,'Even blocks','4 × SP512K large RAM','Parallel 32-bit slices',TEAL,BOX)
    box(867,599,542,'Odd blocks','30 banks × 4 embedded RAMs','512 × 128 bits per bank',TEAL,BOX)
    arrow('M765 535 V443',765,442,-90,TEAL)
    arrow('M974 438 V530',974,531,90,ORANGE)
    a.mono(745,495,'Read previous block',20,TEAL,'end')
    a.mono(994,495,'Replace after use',20,ORANGE)
    a.txt(54,528,'HOST PREPARATION',19,BLUE)
    a.txt(54,564,'Lanczos for files',21,FG,bold=False)
    a.txt(54,596,'Area for live input',21,FG,bold=False)
    a.txt(54,658,'No FPGA scaling',21,NOTE,bold=False)
    a.mono(1513,528,'480p30   /   LAST',19,BLUE)
    a.txt(1513,564,'487,424 bytes',23,FG)
    a.txt(1513,596,'28.76 MB/s local',21,FG,bold=False)
    a.txt(1513,635,'0 reference bytes',21,TEAL)
    a.txt(1513,664,'sent over PCIe',21,TEAL)
    a.txt(54,839,'Mapped resources',28,FG)
    a.txt(1745,839,f"LAST alone uses {last['LUT4']:,} LUT4s, {last['PFUREG']} registers, {last['EBR']} EBRs and {last['LRAM']} LRAMs",23,NOTE,'end',bold=False)
    for j,(idx,label) in enumerate([('LUT4s','LUT4'),('SLICE registers','Registers'),('Block RAMs','EBR'),('Large RAMs','LRAM'),('Multipliers (18x18)','MULT9')]):
        x=54+343*j; scale=2 if j==4 else 1
        n,cap=[int(use[idx][k]*scale) for k in ('used','capacity')]
        a.txt(x,890,label,22,FG)
        a.mono(x+308,890,f'{100*n/cap:.1f}%',21,TEAL,'end')
        a.rect(x,910,308,13,GRID,6)
        a.rect(x,910,308*n/cap,13,TEAL,6)
        a.mono(x,958,f'{n:,} / {cap:,}',22,NOTE)
    a.line(54,989,1745,989,GRID)
    a.txt(54,1035,'The fixed ABI still transfers 3,133,440 bytes in and 524,288 bytes out per picture. The rolling check observes writes and stays outside AV1.',22,NOTE,bold=False,fit=1690)
    export(a,'onchip',1800,1080,name)

def point(k,x,y,r):
    t=(k+.5)*math.pi/8-math.pi/2
    return x+r*math.cos(t),y+r*math.sin(t)
def polygon(pts):return 'M'+' L'.join(f'{x:.3f} {y:.3f}' for x,y in pts)+' Z'
def radar(mode):
    rows=json.loads((D/'scenes.json').read_text())
    full=mode=='full'
    if mode=='transport':rows+=json.loads((D/'retest-clips.json').read_text())
    title={'transport':'On-chip and host references at the 50 ms deadline','held':'Decoded quality on matched input frames','deadline':'Quality at the 50 ms display deadline','full':'On-chip C across the complete 16-video suite'}[mode]
    detail='Each full video   ·   C only   ·   14,850 source ticks per size' if full else 'First 30 ticks per video   ·   Identical input bytes per resolution'
    a=header(1800,1260,title,'Hardware packets   ·   '+detail+'   ·   Common 1080p reference   ·   Square-root radius')
    for j,height in enumerate([360,480]):
        left=50+860*j;x=left+420;y=578;R=258
        a.rect(left,199,840,722,BOX,22)
        a.txt(left+36,251,f'{height}p30',33,FG)
        a.mono(left+800,249,'VMAF   /   100',21,NOTE,'end')
        for k in range(16):
            a.line(x,y,*point(k,x,y,R),GRID,1.5)
            a.mono(*point(k,x,y+7,R+27),f'{k+1:02d}',20,FG,'middle')
        for k in range(4):a.line(x,y,*point(4*k-.5,x,y,R+11),'#637f91',2)
        for score in (4,16,36,64,100):
            radius=R*math.sqrt(score/100)
            a.path(polygon([point(k,x,y,radius) for k in range(16)]),stroke=GRID,w=2)
            a.mono(x+7,y-radius*.98+5,str(score),16,NOTE)
        field='held_vmaf' if mode=='held' else 'd50_vmaf'
        layers=([('boardC-full','C','held_vmaf','Decoded',ORANGE),('boardC-full','C','d50_vmaf','50 ms',TEAL)] if full
                 else [('board','A',field,'A  intra',BLUE),('board','B',field,'B  host',ORANGE),('boardC','C',field,'C  local',TEAL)])
        if mode=='transport':
            layers=[('board','B',field,'B  host',ORANGE),('confirmC-fast','C',field,'C  local',BLUE),('boardD','D',field,'D  local',TEAL)]
        for ix,(group,arch,key,label,color) in enumerate(layers):
            batch=sorted((r for r in rows if r['group']==group and r['arch']==arch and r['height']==height and r['fps']==30 and r['scene']!='cam'),key=lambda r:r['scene'])
            assert len(batch)==16
            scores=[r[key] for r in batch]; pts=[point(k,x,y,R*math.sqrt(v/100)) for k,v in enumerate(scores)]
            dash='stroke-dasharray="9,6"' if color==TEAL else ''
            a.add(f'<path d="{polygon(pts)}" fill="none" stroke="{color}" stroke-width="{4.8 if color==ORANGE else 3.2}" {dash}/>')
            for (u,v),row in zip(pts,batch):
                a.add(f'<circle cx="{u}" cy="{v}" r="{7 if color==ORANGE else 4.2}" fill="{color}" stroke="{BG}" stroke-width="1.2"><title>{html.escape(row["video"])} · {label} · {row[key]:.2f}</title></circle>')
            a.mono(left+32+259*ix,893,label+f'  {statistics.mean(scores):.2f}',21,color)
    for g,tag in enumerate(('POV motion','Aerial detail','Complex motion','Screen content')):
        x=54+430*g
        a.txt(x,978,tag,25,(TEAL,ORANGE,BLUE,PINK)[g])
        for j in range(4):
            k=g*4+j
            a.mono(x,1023+38*j,f'{k+1:02d}',20,NOTE)
            a.txt(x+45,1023+38*j,batch[k]['video'],22,FG,bold=False,fit=352)
    a.line(54,1173,1745,1173,GRID)
    a.txt(54,1221,'Labels show equal-video means. Dashed green overlaps gold when scores match. Deadlines use a modeled 800 kb/s FIFO. Camera runs are separate.',22,NOTE,bold=False,fit=1680)
    export(a,'radar-'+mode,1800,1260,title)
if __name__=='__main__':
    architecture()
    if '--map' not in sys.argv:
        for mode in ['held','deadline','full']:radar(mode)
