"""Print figures from full board traces. Use system Python with pycairo."""
import math, json, statistics, csv
from pathlib import Path
import cairo as c
BASE=Path(__file__).resolve().parent
ROOT=BASE.parent
OUT=BASE/'figures'
OUT.mkdir(exist_ok=True)
def data(stem):return json.loads((ROOT/'results'/(stem+'.json')).read_text())
def trial(exp,i):
    d,=(ROOT/'records').glob(exp+'-*/*/'+i)
    record=lambda name: json.loads((d/(name+'.json')).read_text())
    return record('scores'),record('audit')
ink='#14314b';green='#087468';rust='#b94927';soft='#51687b';line='#d5e2e5';pale='#eff6f6';white='#ffffff'
def rgb(col):return tuple(int(col[n:n+2],16)/255 for n in (1,3,5))
def open_pdf(name,w,h):
    global pdf,p
    pdf=c.PDFSurface(str(OUT/(name+'.pdf')),w,h)
    p=c.Context(pdf)
    box(0,0,w,h,white)
def box(x,y,w,h,col):
    p.set_source_rgb(*rgb(col));p.rectangle(x,y,w,h);p.fill()
def txt(x,y,text,size=9,col=ink,weight=False,align=0):
    p.set_source_rgb(*rgb(col));p.select_font_face('DejaVu Sans',c.FONT_SLANT_NORMAL,c.FONT_WEIGHT_BOLD if weight else c.FONT_WEIGHT_NORMAL)
    p.set_font_size(size)
    w=p.text_extents(str(text)).x_advance
    p.move_to(x-align*w,y);p.show_text(str(text))
def path(pts,col,width=1,dash=()):
    p.set_source_rgb(*rgb(col));p.set_line_width(width);p.set_dash(dash)
    p.move_to(*pts[0])
    for xy in pts[1:]:p.line_to(*xy)
    p.stroke();p.set_dash(())
def rule(x0,y0,x1,y1,col=line,width=.7,dash=()):path([(x0,y0),(x1,y1)],col,width,dash)
def dot(x,y,r,col):
    p.set_source_rgb(*rgb(col));p.arc(x,y,r,0,2*math.pi);p.fill()
def finish():pdf.finish()
def compact():
    open_pdf('headline',460,89)
    txt(3,11,'F    /    ON-CHIP',8.4,ink,True)
    txt(145,11,'Reserved VMAF',8.4,ink,True)
    txt(313,11,'Full-flight p95 (ms)',8.4,ink,True)
    for i,(label,stem,kind,col) in enumerate([('Earlier · 800 kb/s','original','filter',soft),
                        ('Control · 784 kb/s','control','current',rust),('Revised · 784 kb/s','final','filter',green)]):
        def pair(scope):
            r,=[x for x in data(stem+'_receiver') if x['arch']=='F' and x['scope']==scope and x['process']==kind]
            return r
        v=pair('holdout_flight')['d50_vmaf']
        d=pair('full_flight')['delay_p95']
        y=30+20*i
        txt(3,y+3,label,8.5,ink,i==2)
        for x,n,lim in [(145,v,25),(313,d,410)]:
            box(x,y-4,101,8,pale);box(x,y-4,101*n/lim,8,col)
            txt(x+142,y+3,f'{n:.2f}',8.6,col,True,1)
    for x,t in [(145+101*23/25,23),(313+101*42/410,42)]:
        rule(x,17,x,79,ink,.8,[2,2]);txt(x,87,str(t),7.3,ink,False,.5)
    finish()
def cadence():
    open_pdf('keys',460,137)
    txt(6,12,'BANDO    /    ACTUAL KEYFRAME POSITIONS',8,ink,True)
    for x,col,t in [(289,ink,'First'),(333,rust,'Cut'),(373,green,'Periodic')]:
        box(x,5,5,7,col);txt(x+9,12,t,8,soft)
    for j,(run,name) in enumerate([('controlF','90 limit'),('radioF','45 limit')]):
        _,q=trial(run,'01');y=40+j*40
        txt(5,y+3,name,8.6,ink,True)
        txt(456,y+3,len(q['keys']),8.6,ink,True,1)
        rule(54,y,431,y,soft,.8)
        for k in q['keys']:
            x=54+k/1350*377
            h=13 if k in q['cuts'] or not k else 8
            box(x-1.0,y-h,2.0,2*h,rust if k in q['cuts'] else ink if not k else green)
    for sec in range(0,46,5):
        x=54+sec/45*377;rule(x,97,x,102,soft);txt(x,112,sec,8,soft,False,.5)
    txt(242,131,'Time from the start of the recording (s)',8,soft,False,.5)
    finish()
def queue():
    open_pdf('queue',460,252)
    w=391;lo=54
    prior=trial('controlF','01')[0];new=trial('radioF','01')[0]
    txt(4,12,'BANDO    /    ON-CHIP    /    ONE 45 s RUN PER IMAGE',8.3,ink,True)
    for xx,col,s in [(300,rust,'Control'),(373,green,'Revised')]:
        rule(xx,9,xx+15,9,col,2);txt(xx+19,12,s,8,soft)
    for j,(key,limits,ticks,title,budget) in enumerate([('bytes',(72,101),(74,82,90,98),'Payload per 30 pictures (kB)',98),('delay_ms',(0,425),(0,50,200,400),'Delivery after serialization (ms)',50)]):
        top=41+j*108;hh=72
        X=lambda k:lo+w*k/1350
        Y=lambda v:top+hh-hh*(v-limits[0])/(limits[1]-limits[0])
        txt(4,top-11,title,9,ink,True)
        for v in ticks:
            y=Y(v);rule(lo,y,lo+w,y,line,.55);txt(lo-7,y+2.6,v,7.6,soft,False,1)
        for sec in range(0,46,5):
            x=X(30*sec);rule(x,top,x,top+hh,line,.5)
            if j==1:txt(x,top+hh+12,sec,7.8,soft,False,.5)
        rule(lo,Y(budget),lo+w,Y(budget),ink,.9,[3,2])
        p.save();p.rectangle(lo,top-1,w,hh+1);p.clip()
        for t,col in [(prior,rust),(new,green)]:
            a=t[key]
            if not j:a=[sum(a[i-29:i+1])/1000 for i in range(29,len(a))]
            path([(X(i+(0 if j else 29)),Y(v))for i,v in enumerate(a)],col,1.15)
        p.restore()
    txt(246,248,'Source time (s)',8,soft,False,.5)
    finish()
def clips():
    open_pdf('clips',460,351)
    txt(4,12,'COMPLETE FILES    /    DISPLAY VMAF AT 50 ms',8.5,ink,True)
    for x,col,s in [(267,rust,'Control'),(329,green,'Revised')]:
        dot(x,9,3,col);txt(x+6,12,s,8,soft)
    txt(457,12,'kb/s',8,ink,True,1)
    n=0
    for i in range(1,17):
        def val(run,method):
            a,=[r for r in data(run+'_receiver_clips')if r['scene']==f'{i:02}' and r['scope']=='full_clip' and r['arch']=='F' and r['process']==method];return a
        a,b=val('control','current'),val('final','filter')
        z,=[r for r in data('final_scenes') if r['scene']==f'{i:02}' and r['scope']=='full' and r['arch']=='F']
        y=36+(i-1)*18.4
        if i%2:box(0,y-10,460,18,pale)
        txt(4,y+2,str(i).zfill(2),7.5,soft);txt(23,y+2,b['name'].replace('Euro Truck Simulator 2','Euro Truck Sim. 2'),8.2,ink,i<3)
        for j in range(0,51,10):rule(143+j*5.32,y-10,143+j*5.32,y+8,line,.6)
        left=143+a['d50_vmaf']*5.32;right=143+b['d50_vmaf']*5.32
        assert max(left,right)<417
        if right>left:n+=1
        rule(left,y,right,y,soft,1.05)
        dot(left,y,3.1,rust);dot(right,y,3.1,green)
        txt(456,y+2.3,round(z['kbps']),8,ink,False,1)
    for j in range(0,51,10):txt(143+j*5.32,335,j,8,soft,False,.5)
    txt(4,335,'On-chip encoder',8,ink,True)
    print('Clips improved over control',n)
    finish()
if __name__=='__main__':
    cadence();queue()
    if (ROOT/'results/final_receiver_clips.json').exists():clips();compact()
