"""Draw the per-clip luma comparisons and audit the full-frame totals."""
from pathlib import Path
from html import escape
import csv
import ctypes as ct
import hashlib
import json
import os
import sys
os.nice(max(0,19-os.nice(0)))
if hasattr(os,'sched_setaffinity'):
    os.sched_setaffinity(0,{max(os.sched_getaffinity(0))})

HERE=Path(__file__).resolve().parent
BG='#091523'; PANEL='#102337'; TEXT='#eef7fc'; NOTE='#a6bed2'; GRID='#3b5368'
MINT='#59e6c2'; AMBER='#ffcf6f'; BLUE='#87baff'
def read(path):
    with path.open() as f:return list(csv.DictReader(f))
def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def check(group):
    receipts=json.loads((HERE/'results.json').read_text())
    r=receipts['groups'][group]
    for k,h in r['csv'].items():
        assert h==sha(HERE/f'{group}-{k}.csv')
    for f,key in [('analyze.py','analysis_sha256'),('cost.cpp','source_sha256')]:
        assert receipts[key]==sha(HERE/f)
    frames=read(HERE/f'{group}-frames.csv')
    scenes=read(HERE/f'{group}-clips.csv')
    modes=read(HERE/f'{group}-summary.csv')
    assert len(frames)==r['inter'] and len(scenes)==16
    for sc in scenes:
        rows=[x for x in frames if sc['scene']==x['scene']]
        assert [int(x['frame']) for x in rows]==[j for j in range(int(sc['frames'])) if j%30]
        for m in modes:
            k=m['mode']
            assert int(sc[k])==sum(int(x[k]) for x in rows)
    for m in modes:
        k=m['mode']
        assert r[k]==sum(int(row[k]) for row in scenes)==int(m['sad'])
    return r
def segments(group):
    clips=read(HERE/f'{group}-clips.csv')
    metrics=[m['mode'] for m in read(HERE/f'{group}-summary.csv')]
    scopes={'pov_01_04':clips[:4], 'aerial_05_08':clips[4:8],
            'complex_09_12':clips[8:12], 'screen_13_16':clips[12:],
            'exclude_article':clips[:15], 'article':clips[15:], 'all':clips}
    rows=[]
    for label,subset in scopes.items():
        def total(k):return sum(int(c[k]) for c in subset)
        center=total('center')
        rows.append(dict(scope=label,clips=len(subset),inter=total('inter'),
                    center=center,**{k+'_pct':round(100*(center-total(k))/center,6) for k in metrics[1:]},
                    correction_delta_pct=round(100*(total('nonzero_gain2')-total('corrections'))/total('nonzero_gain2'),6)))
    with (HERE/f'{group}-segments.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
def png(src,w,h):
    # Render native SVG through the local Cairo and librsvg system libraries.
    cairo=ct.CDLL('libcairo.so.2')
    svg=ct.CDLL('librsvg-2.so.2')
    go=ct.CDLL('libgobject-2.0.so.0')
    v=ct.c_void_p; s=ct.c_char_p; i=ct.c_int
    def fn(lib,name,out,*types):
        func=getattr(lib,name); func.argtypes=types; func.restype=out
        return func
    surface=fn(cairo,'cairo_image_surface_create',v,i,i,i)(0,w,h)
    cr=fn(cairo,'cairo_create',v,v)(surface)
    handle=fn(svg,'rsvg_handle_new_from_file',v,s,v)(os.fsencode(src),None)
    assert surface and cr and handle
    assert fn(svg,'rsvg_handle_render_cairo',i,v,v)(handle,cr)
    assert not fn(cairo,'cairo_surface_write_to_png',i,v,s)(surface,os.fsencode(src.with_suffix('.png')))
    fn(go,'g_object_unref',None,v)(handle)
    fn(cairo,'cairo_destroy',None,v)(cr)
    fn(cairo,'cairo_surface_destroy',None,v)(surface)
def plot(group):
    scenes=read(HERE/f'{group}-clips.csv')
    totals={m['mode']:float(m['reduction_pct']) for m in read(HERE/f'{group}-summary.csv')}
    n=sum(int(row['inter']) for row in scenes)
    keys=['global9','fine81','local9']
    cols=[(428,'Global · 16 px steps',AMBER),(830,'Global · 2 px steps',BLUE),(1232,'Local · 16 px steps',MINT)]
    bound=max(50,int(max(float(r[k+'_pct']) for r in scenes for k in keys)//10+1)*10)
    w,h=1660,1120
    pieces=[f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Native luma prediction improvements per clip">']
    def text(x,y,value,sz,color=TEXT,weight=400,anchor='start',family='DejaVu Sans'):
        pieces.append(f'<text x="{x}" y="{y}" font-family="{family}" font-weight="{weight}" font-size="{sz}" fill="{color}" text-anchor="{anchor}">{escape(value)}</text>')
    def rect(x,y,width,height,color,r=0):
        pieces.append(f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="{r}" fill="{color}"/>')
    rect(0,0,w,h,BG)
    text(48,49,'TRANSCODIUM     /     NATIVE 854 × 480     /     OFFLINE LUMA SEARCH',20,MINT,600)
    text(48,108,'How much prediction error can one translation remove?',43,TEXT,700)
    scope='C full files' if group=='boardC-full' else 'D three-second windows'
    text(48,151,f'{scope}   ·   {n:,} inter pictures   ·   Pooled SAD reduction versus the co-located predictor   ·   Common scale 0–{bound}%',23,NOTE)
    rect(36,180,w-72,850,PANEL,18)
    text(60,228,'Scene',24,TEXT,600)
    for k,(x,title,color) in zip(keys,cols):
        text(x,225,title,24,color,600)
        text(x,257,('One vector' if k!='local9' else 'Per 16 × 16 patch')+('   ·   ±8 px' if k=='fine81' else '   ·   ±16 px'),18,NOTE)
    def bars(y,values):
        for (x,title,color),v in zip(cols,values):
            rect(x,y-13,260,12,GRID,5)
            if v>0: rect(x,y-13,260*v/bound,12,color,3)
            text(x+351,y,f'{v:.2f}%',20,TEXT,600,'end','DejaVu Sans Mono')
    for j,r in enumerate(scenes):
        y=301+42*j
        if j and j%4==0:rect(56,y-29,w-112,1,GRID)
        text(60,y,r['scene'],19,NOTE,400,'start','DejaVu Sans Mono')
        text(108,y,r['name'],21,TEXT)
        bars(y,[float(r[k+'_pct']) for k in keys])
    rect(56,957,w-112,2,GRID)
    text(60,1003,'Pooled over all clips',23,TEXT,600)
    bars(1003,[totals[k] for k in keys])
    text(48,1080,'Each option uses the same decoded previous frame. The scores exclude vector signaling and reconstruction feedback.',21,NOTE)
    pieces.append('</svg>')
    src=HERE/f'{group}.svg'
    src.write_text(''.join(pieces))
    png(src,w,h)
if __name__=='__main__':
    if len(sys.argv)>1:
        plot(sys.argv[1]); segments(sys.argv[1])
    else:
        for group in ('boardD-extended','boardC-full'):
            r=check(group); plot(group); segments(group)
            print(group,r['inter'],'inter frames checked')
