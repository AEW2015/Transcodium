from pathlib import Path
from hashlib import sha256
import sys,shutil
from stage import stage,ROOT
HERE=Path(__file__).resolve().parent
def copy(arch,files,d):
    base=ROOT/('F/build/map_view' if arch=='F' else 'H/build/map_ready')
    manifest={name:h for h,name in (s.split() for s in (base/'inputs.sha256').read_text().splitlines())}
    for name in files:
        source=base/'inputs'/name
        if sha256(source.read_bytes()).hexdigest()!=manifest['inputs/'+name]:raise ValueError(source)
        shutil.copy(source,d/name)
def codec():
    return [Path(f).name for f in (ROOT/'B/sources.f').read_text().splitlines()]+['strip_store.sv','motion_cache.sv','aligned_sad.sv','fpv_mv_syntax.sv']
def prepare(tag):
    out=HERE/'build'/tag
    d=out/'rtl'
    d.mkdir(parents=True,exist_ok=True)
    files=codec()+['last_ram.sv','motion_last.sv']
    copy('F',files,d)
    if tag=='F11':print(stage(d))
    elif tag=='F15':
        import fine
        print(fine.stage(d))
    elif tag!='F9':raise ValueError(tag)
    sim=(ROOT/'F/build/staged/rtl/pilot_scaler.sv').read_text()
    (d/'SP512K.sv').write_text(sim[sim.rindex(chr(96)+'ifdef VERILATOR'):])
    (d/'core.f').write_text('\n'.join(files+['SP512K.sv'])+'\n')
    for name in ['core.sv','driver.cpp']:shutil.copy(HERE/name,out/name)
    if tag=='F15':
        import driver15
        (out/'driver.cpp').write_text(driver15.make((HERE/'driver.cpp').read_text()))
if __name__=='__main__':prepare(sys.argv[1])
