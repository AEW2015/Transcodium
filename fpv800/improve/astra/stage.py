"""Page-aligned 480p30 LPC7 record compaction for private map_view/map_ready RTL copies."""
from pathlib import Path
from hashlib import sha256
from dataclasses import dataclass,asdict
import json, difflib
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
INPUT={'F':ROOT/'F/build/map_view/inputs','H':ROOT/'H/build/map_ready/inputs'}
DMA='dma_bench_wide.sv'
INGRESS='ingress_pair.sv'
ENC='lpc7_encode.sv'
C2H=524288
BASE={
'F':{DMA:'c74b61574b0df17a4834db67d3d53204f20df76e68f590be551426ab6659db5e',INGRESS:'178af9119c61da2d86a8b60576f6a7b3f89bd0fb0cb0199d71f743a98e651092',ENC:'7928a3105a197bc4c636ca2b26399f8a2e600786b0a15e43767b23853b0ee29e'},
'H':{DMA:'928706e8f6f1d7dfc2ee095b4388022dbd6ee253087aac2184e1527ddbfe5fd9',INGRESS:'0ff86b649ef3c5a082fda27a1decdbb181046caf19c86752529b568e0f619e9d',ENC:'10cfbd300caa8856bdffdfe9d4caa3496dd9b177cb1915d1c0cdf0d413ad12bd'}}
AFTER={0: {'F': {'dma_bench_wide.sv': '63a616f7593777b06749ba79867a27a5dd4c1f6c2eb0ba8b04b1f2e3e434a9eb',
           'ingress_pair.sv': 'cb48dbde2ca5eda46a8577ec9cc487e7775acf86c71ad9d2ebc513fdb947ce8e'},
     'H': {'dma_bench_wide.sv': '4cb72b56a1e3fa3c95024a9d8826a6f17b8a0e614aa2946e1b80a283fe2ac3e9',
           'ingress_pair.sv': '3c79c8b82c8ddf8d628e0530c015db6254f6aa64111d5c51030084809ce59543'}},
 32: {'F': {'dma_bench_wide.sv': '6c28a1aac6e4f8835d1c124de88567e46f225057eaee7b48be923c4205cd6944',
            'ingress_pair.sv': 'a585e13415ab7105ee998e8d54754e6388cefd80effa0cc67548b5c6b91a0b87'},
      'H': {'dma_bench_wide.sv': 'e35bac68d97341661881d127ae01c07826e8b310c31f388887cb3f133606d15a',
            'ingress_pair.sv': 'f7f6206ecf447f431f80c777e2b5d47c42b46210e53d32dd52b8b1f47cfa15d2'}}}
@dataclass(frozen=True)
class Layout:
    pad:int
    stride:int
    h2c:int
    words:int
    packets:int
    c2h:int=C2H
def layout(pad):
    if type(pad)!=int or pad not in (0,32,64):raise ValueError('pad must be 0, 32 or baseline 64')
    stride=384+4*pad
    size=1792*stride+4096
    if size%4096:raise ValueError('misaligned guard')
    return Layout(pad,stride,size,size//4,size//128)
def digest(data):
    return sha256(data).hexdigest()
def edit(s,old,new):
    if s.count(old)!=1 or new in s:raise ValueError('unexpected source near '+old)
    return s.replace(old,new)
def revise(a,pad,name,source):
    if digest(source)!=BASE[a][name]:raise ValueError(f'unexpected {a} {name} digest')
    g=layout(pad)
    if pad==64 or name==ENC:return source
    s=source.decode()
    if name==DMA:
        s=edit(s,"duration == 32'd1150976",f"duration == 32'd{g.h2c}")
        s=edit(s,"PACKETS = 15'd8992;",f"PACKETS = 15'd{g.packets};")
        s=edit(s,'8,992 non-crossing requests',f'{g.packets:,} non-crossing requests')
    elif name==INGRESS:
        s=edit(s,"pad_words = 8'd64;",f"pad_words = 8'd{pad};")
        s=edit(s,"total == 20'd287743",f"total == 20'd{g.words-1}")
        op='==' if a=='F' else '!='
        s=edit(s,f'total {op} 287744',f'total {op} {g.words}')
    return s.encode()
def validate(rtl,arch,pad):
    data={}
    for name,h in BASE[arch].items():
        out=revise(arch,pad,name,(Path(rtl)/name).read_bytes())
        if name==ENC or pad==64:continue
        if digest(out)!=AFTER[pad][arch][name]:raise ValueError(f'unexpected revised {name}')
        data[name]=out
    return data
def apply(rtl,arch,pad):
    rtl=Path(rtl).resolve()
    if not rtl.is_relative_to(ROOT/'improve') or any((rtl/n).is_symlink() for n in BASE[arch]):
        raise ValueError('choose a private RTL copy under fpv800/improve')
    data=validate(rtl,arch,pad)
    for name,b in data.items():
        p=rtl/('.'+name+'.compact')
        with p.open('xb') as f:f.write(b)
        p.replace(rtl/name)
    return {n:digest(b) for n,b in data.items()}
def report():
    for a,root in INPUT.items():
        for pad in AFTER:
            diff=''
            for n,out in validate(root,a,pad).items():
                diff+=''.join(difflib.unified_diff((root/n).read_text().splitlines(True),
                   out.decode().splitlines(True),fromfile='a/'+n,tofile='b/'+n))
            (HERE/f'{a}{pad}.patch').write_text(diff)
    (HERE/'transport.json').write_text(json.dumps(dict(baseline=BASE,updated=AFTER,
        layouts=[asdict(layout(p)) for p in (64,32,0)]),indent=2)+'\n')
if __name__=='__main__':
    import sys
    if sys.argv[1:]==['report']: report()
    else: print(json.dumps(apply(sys.argv[3],sys.argv[1],int(sys.argv[2])),indent=2))
