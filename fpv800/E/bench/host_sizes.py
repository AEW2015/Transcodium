"""Extend the verified D tiler to native 540/720/1080, checking against the scalar packer."""
from pathlib import Path
import sys,subprocess,hashlib
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root))
from J.ddr import lpc7k
from sweep import GEOM,path
base=root/'E/fast'
(base/'build').mkdir(exist_ok=True,parents=True)
src=(root/'C/fast/tiler.cpp').read_text()
src=src.replace('(W==854 && H==480)', '(W==854 && H==480) || (W==960 && H==540) || (W==1280 && H==720) || (W==1920 && H==1080)')
src=src.replace('dest+=384','dest+=(H==1080 ? 384 : 640)')
src=src.replace('                if constexpr(H==360)', '''                if constexpr(H==540) {
                    if (y==528) {block<W,H,16,12>(src,dest,x,y);continue;}
                }
                if constexpr(H==1080) {
                    if (y==1072) {block<W,H,16,8>(src,dest,x,y);continue;}
                }
                if constexpr(H==360)''')
for h in [540,720,1080]:
    src+=f'extern "C" void tile{h}(const uint8_t *s,uint8_t *d){{tile<{GEOM[h]},{h}>(s,d);}}\n'
(base/'tiler.cpp').write_text(src)
py=(root/'D/fast/pack.py').read_text().replace('((640,360),(854,480))',str(lpc7k.SHAPES)).replace('expected 640x360 or 854x480','unsupported geometry').replace('lib.tile360 if w==640 else lib.tile480',"getattr(lib,'tile'+str(h))")
(base/'pack.py').write_text(py)
if '--generate' in sys.argv:sys.exit()
from E.fast.pack import Tiler,LIBRARY
for h,w in GEOM.items():
    til=Tiler(w,h)
    for idx in ['01','16','cam']:
        source=path(idx,h,30,30)
        with source.open('rb') as f:
            for j in (0,9,29):
                f.seek(j*w*h*3//2)
                raw=f.read(w*h*3//2)
                ref=lpc7k.pack(raw,w,h)
                assert til.pack(raw).raw==ref
                assert til.pack(memoryview(raw)).raw==ref
    print(w,h,'18 packets pass')
print(hashlib.sha256(LIBRARY.read_bytes()).hexdigest())
