"""Render from the timing manifests and real hardware score tables. Use the system Python."""
from pathlib import Path
import json,sys,math
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.common import *
import C.bench.plot as gfx
from C.bench.plot import BG,FG,TEAL,BLUE,ORANGE,GRID,NOTE,BOX,INNER,header,point,polygon
OUT=HERE/'results'
gfx.D=OUT
violet='#c0a5ff'

def diagram():
    info={v['arch']:v for v in read(ROOT/'E/results/implementation.json') if v.get('sha256') in [r[2] for r in ROUTES.values()]}
    for a,i in info.items():
        assert not i['violations'] and digest(ROOT/i['directory']/'routed.twr')==i['timing_sha256']
        assert digest(ROOT/i['directory']/'routed.bit')==ROUTES[a][2]
    (OUT/'diagram-inputs.json').write_text(json.dumps(dict(implementation=info,policies=policy_files()),indent=2))
    b=header(1800,1190,'One prediction reference, two ways to store it',
        '854 × 480 native I420 input    /    FPGA motion search across nine positions    /    AV1 key at startup, a cut or 90 pictures')
    def arrow(x,y,end,c=NOTE):
        b.line(x,y,end,y,c,3)
        b.path(f'M{end-13} {y-8} L{end} {y} L{end-13} {y+8}',stroke=c,w=3)
    def box(x,y,w,title,line1,line2,c):
        b.rect(x,y,w,124,INNER,12)
        b.txt(x+18,y+35,title,25,c,fit=w-34)
        b.txt(x+18,y+71,line1,22,FG,bold=False,fit=w-34)
        b.txt(x+18,y+103,line2,20,NOTE,bold=False,fit=w-34)
    for j,(a,c) in enumerate([('F',TEAL),('H',ORANGE)]):
        i=info[a];y=202+465*j
        b.rect(46,y,1708,436,BOX,18)
        b.txt(82,y+49,['Sol    /    On-chip memory','Terra    /    LPDDR4'][j],34,c)
        b.mono(1718,y+46,f'{a}    ·    {i["directory"]}    ·    routed    ·    hot setup +{i["setup_hot_ns"]:.3f} ns',22,NOTE,'end')
        b.rect(515,y+78,858,274,'#0b1b2b',16)
        b.mono(546,y+112,'CERTUSPRO-NX     /     83⅓ MHz CODEC',20,c)
        box(82,y+142,359,'Host input',('Adaptive 7 × 7 contrast','Adaptive 13 × 13 contrast')[j],
            ('Motion gain 5','Motion gain 5 or 9')[j],BLUE)
        box(545,y+142,287,'PCIe + tile FIFO','One native picture','DMA at 250 MHz',BLUE)
        box(902,y+142,439,'AV1 encoder','Predict, transform, reconstruct','16 × 16 blocks    /    Q index 160',c)
        box(1444,y+142,273,'Host output','AV1 packet framing','800 kb/s link model',BLUE)
        for x,end in [(441,545),(832,902),(1341,1444)]:arrow(x,y+204,end-5)
        b.rect(545,y+288,796,50,'#292845',9)
        b.mono(565,y+320,('EBR + LRAM    /    read old block before overwrite','AXI 256-bit    /    burst write and readback')[j],21,violet,fit=719)
        b.path(f'M1265 {y+266} v22 m-7 -8 l7 8 l7 -8 M1300 {y+288} v-22 m-7 8 l7 -8 l7 8',stroke=violet,w=2.5)
        b.mono(84,y+316,'CHROMA PRESERVED',19,TEAL)
        if j:
            arrow(1341,y+312,1434,violet)
            b.path(f'M1354 {y+304} l-13 8 l13 8',stroke=violet,w=3)
            b.txt(1444,y+316,'LPDDR4   /   2 slots',22,violet)
        else:b.txt(1444,y+316,'No external RAM',22,violet)
        b.line(82,y+370,1718,y+370,GRID,2)
        for k,msg in enumerate([f'{i["LUT4"]:,} LUT4',f'{i["FF"]:,} FF',f'{i["EBR"]} / 208 EBR',f'{i["LRAM"]} / 7 LRAM',f'{i["MULT9"]} MULT9',f'{i["ACC54"]} ACC54']):
            b.mono(84+k*283,y+411,msg,22,FG)
    b.txt(52,1158,'Host filters operate on native pictures. The previous reconstruction stays on the FPGA or its attached memory. Boxes show function.',22,NOTE,bold=False,fit=1690)
    gfx.export(b,'architecture',1800,1190,'Device resources from the exact routed F and H builds. Host and FPGA functions are shown separately.')

def radar():
    inputs=[r for r in read(OUT/'scenes.json') if r['scope']=='holdout']
    panels=[('F','control','Unfiltered F',BLUE),('F','sol','Sol  ·  on-chip',TEAL),('H','terra','Terra  ·  LPDDR4',ORANGE)]
    rows=[[r for r in inputs if (r['arch'],r['entry'])==(a,p)] for a,p,l,c in panels]
    for rr in rows:assert [r['scene'] for r in rr]==[f'{j:02}' for j in range(1,17)]
    b=header(2100,1200,'What survives the 50 ms deadline?',
        'Physical FPGA playbacks    /    One spoke per video    /    Held-out frames at 30 fps    /    Larger radius indicates a higher score')
    for k,(field,title) in enumerate([('d50_vmaf','VMAF'),('d50_neg','VMAF NEG'),('d50_ssim','SSIM')]):
        left=48+678*k;x,y,R=left+323,562,239
        top=1 if k==2 else math.ceil(max(r[m] for r in inputs for m in ('d50_neg','d50_vmaf'))/10)*10
        b.rect(left,204,646,674,BOX,20)
        b.txt(left+27,258,title,32,FG)
        b.mono(left+617,256,f'0 – {top}   /   linear',20,NOTE,'end')
        for j in range(16):
            b.line(x,y,*point(j,x,y,R),GRID,1.8)
            b.mono(*point(j,x,y+8,R+29),f'{j+1:02d}',21,FG if j>1 else ORANGE,'middle')
        for l in range(1,6):
            b.path(polygon([point(j,x,y,R*l/5) for j in range(16)]),stroke=GRID,w=1.8)
        for rr,(_,_,name_,c) in zip(rows,panels):
            points=[point(j,x,y,R*r[field]/top) for j,r in enumerate(rr)]
            b.path(polygon(points),stroke=c,w=3.5)
            for px,py in points:b.rect(px-4,py-4,8,8,c,3)
        b.mono(x,854,'Rings   '+ '   '.join(f'{l*top/5:g}' for l in range(1,6)),20,NOTE,'middle')
    for j,(_,_,s,c) in enumerate(panels):
        l=54+679*j;b.line(l,929,l+54,929,c,6);b.txt(l+72,939,s,29,c)
    for j,r in enumerate(rows[0]):
        xx,yy=55+(j//4)*510,1005+(j%4)*43
        b.mono(xx,yy,r['scene'],21,ORANGE if j<2 else NOTE)
        b.txt(xx+48,yy,r['title'],24,FG,bold=False,fit=448)
    gfx.export(b,'radar',2100,1200,'Deadline-aware VMAF, VMAF NEG and SSIM on held-out time ranges within all 16 videos.')
def matrix():
    rows=read(OUT/'summary.json')
    b=header(1800,1040,'Run each setting on both memory systems',
        'Flight clips 01 and 02    /    Equal weight per clip    /    Held-out pictures at the 50 ms deadline    /    Physical FPGA')
    for k,(metric,label,digits) in enumerate([('d50_vmaf','VMAF',2),('d50_neg','VMAF NEG',2),('d50_ssim','SSIM',4)]):
        y=220+k*254
        b.rect(50,y,1700,232,BOX,18)
        b.txt(82,y+56,label,30,FG)
        for j,p in enumerate(['control','sol','terra']):
            x=443+j*425
            b.txt(x,y+54,['Unfiltered','Sol','Terra'][j],26,NOTE)
            for n,(a,c) in enumerate([('F',TEAL),('H',ORANGE)]):
                val,=[r[metric] for r in rows if r['scope']=='holdout-flight' and r['arch']==a and r['entry']==p]
                vmax=1 if metric.endswith('ssim') else max(r[metric] for r in rows if r['scope']=='holdout-flight')*1.08
                yy=y+105+n*72
                if j==0:b.txt(82,yy+8,['F    On chip','H    LPDDR4'][n],26,c)
                b.rect(x,yy-12,244,20,INNER,5)
                b.rect(x,yy-12,max(1,244*val/vmax),20,c,5)
                b.mono(x+268,yy+7,f'{val:.{digits}f}',26,FG)
    b.txt(55,1012,'Rows share a scale within each panel. Both controls use motion gain 9. The native inputs and key positions are identical across all six runs.',22,NOTE,bold=False,fit=1680)
    gfx.export(b,'matrix',1800,1040,'Physical crossover experiments on the two FPV recordings.')
if __name__=='__main__':
    diagram()
    if (OUT/'summary.json').exists():radar();matrix()
