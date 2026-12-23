#!/usr/bin/env python3
"""Make a 6.4 × 4.4 inch embedded-font vector PDF using the model CSVs."""
from pathlib import Path
import csv
import cairo

HERE=Path(__file__).resolve().parent
W,H=6.4*72,4.4*72
NAVY,TEAL,RUST='#14314b','#087468','#ba502b'
TEXT,LINE,MINT,SKY='#445e70','#c4d2d8','#e8f4f1','#f1f5f8'

def read(name):
    with (HERE/name).open() as f:
        return list(csv.DictReader(f))

def color(code):
    ctx.set_source_rgb(*[int(code[i:i+2],16)/255 for i in (1,3,5)])

def rect(x,y,w,h,c):
    color(c)
    ctx.rectangle(x,y,w,h)
    ctx.fill()

def label(x,y,s,size=9,col=NAVY,bold=False,align='left',width=None):
    ctx.select_font_face('DejaVu Sans',cairo.FONT_SLANT_NORMAL,
                         cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)
    xb,yb,tw,th,xadvance,_=ctx.text_extents(s)
    x0=x-{'left':0,'right':xadvance,'center':xadvance/2}[align]
    assert x0+xb>=0 and x0+xb+tw<=W and y+yb>=0 and y+yb+th<=H, s
    if width is not None:
        assert tw<=width,(s,tw,width)
    color(col)
    ctx.move_to(x0,y)
    ctx.show_text(s)

def draw():
    sc=read('density.csv')
    mem=read('memory.csv')
    data=[q for q in read('measured-k.csv') if q['cohort']=='boardK']
    assert len(sc)==len(mem)==len(data)==5
    assert [q['height'] for q in sc]==[q['height'] for q in mem]==[q['height'] for q in data]
    rect(0,0,W,H,'#ffffff')
    label(9,18,'How picture size changes the link and memory budget',14,NAVY,True,width=W-18)
    label(9,33,'Scenario at 30 fps',8.7,TEAL,True)
    label(105,33,'Keep the 480p budget of 0.06375 AV1 bits per visible pixel.',8.7,TEXT)
    for x,upper,lower,alignment in [
            (10,'Size','visible','left'),(64,'AV1 target','Mb/s','left'),
            (222,'Wire time','ms / picture','right'),(246,'One LAST slot','KiB','left'),
            (448,'AXI payload','MB/s','right')]:
        label(x,52,upper,8.5,NAVY,True,alignment)
        label(x,63,lower,7.8,TEXT,False,alignment)
    rect(8,68,W-16,.7,NAVY)
    for i,(s,m) in enumerate(zip(sc,mem,strict=True)):
        y=82+18*i
        if i==1:
            rect(8,y-12,W-16,17.5,MINT)
            rect(8,y-12,2,17.5,TEAL)
        target=float(s['net_equal_visible_kbps'])/1000
        wire=float(s['wire_equal_visible_ms_at_784'])
        last=float(m['LAST_KiB'])
        axi=float(m['axi_inter_MBps'])
        label(13,y,s['height']+'p',9,NAVY,True)
        rect(64,y-6,55,4.6,'#dce8e7')
        rect(64,y-6,55*target/4,4.6,TEAL)
        label(156,y,f'{target:.3f}',9,TEAL,True,'right')
        label(222,y,f'{wire:.1f}',9,RUST if wire>1000/30 else NAVY,wire>1000/30,'right')
        rect(246,y-6,68,4.6,'#dce4eb')
        rect(246,y-6,68*last/2200,4.6,NAVY)
        label(363,y,f'{last:,.1f}',9,NAVY,False,'right')
        label(448,y,f'{axi:.1f}',9,NAVY,False,'right')
    rect(8,161,W-16,.7,LINE)
    label(9,173,'Wire time uses a fixed 784 kb/s link. Above 33⅓ ms, the queue grows at 30 fps.',8.4,RUST,True,width=W-18)
    label(9,185,'LAST includes coded padding. AXI counts one prior read, one write and one readback per inter picture.',8,TEXT,width=W-18)
    rect(8,196,W-16,92,SKY)
    label(15,210,'Earlier LPDDR4 hardware screen',10,NAVY,True)
    label(445,210,'K encoder  /  16 clips × 30 pictures per size',8.3,TEXT,False,'right')
    pos=[192,255,318,381,444]
    for i,d in enumerate(data):
        x=pos[i]
        label(x,226,d['height']+'p',8.5,NAVY,True,'right')
        for y,key,digits in [(242,'mean_scene_kbps',1),(260,'d50_vmaf',2),(278,'d50_late',0)]:
            v=float(d[key])
            label(x,y,f'{v:.{digits}f}',9,RUST if y==278 and v>0 else NAVY,y==278 and v>0,'right')
    for y,s in [(242,'Actual AV1 kb/s'),(260,'50 ms VMAF'),(278,'Late pictures / 480')]:
        label(15,y,s,8.6,TEXT)
    for y in (230,247,265):
        rect(15,y,W-30,.45,LINE)
    label(9,300,'The K screen held the 800 kb/s cap fixed and used collocated prediction. Delay includes measured',8,TEXT,width=W-18)
    label(9,311,'service and modeled serialization. Its scores do not predict quality at the projected rates above.',8,TEXT,width=W-18)

if __name__=='__main__':
    assert __debug__
    with cairo.PDFSurface(str(HERE/'scaling.pdf'),W,H) as pdf:
        pdf.set_metadata(cairo.PDF_METADATA_TITLE,'Transcodium AV1 | Scaling from 480p30')
        pdf.set_metadata(cairo.PDF_METADATA_CREATE_DATE,'2026-12-23T00:00:00Z')
        ctx=cairo.Context(pdf)
        opts=cairo.FontOptions()
        opts.set_hint_metrics(cairo.HINT_METRICS_OFF)
        ctx.set_font_options(opts)
        draw()
        ctx.show_page()
