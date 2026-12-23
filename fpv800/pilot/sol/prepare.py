"""Build a direct Verilator wrapper around an unmodified copy of pilot's F codec."""
from pathlib import Path
from hashlib import sha256
import shutil
from stage import stage,replace
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
old=ROOT/'improve/sol'
base=ROOT/'F/build/map_stretch'
out=HERE/'build/F11'
d=out/'rtl'
d.mkdir(parents=True,exist_ok=True)
files=[Path(f).name for f in (ROOT/'B/sources.f').read_text().splitlines()]+['strip_store.sv','motion_cache.sv','aligned_sad.sv','fpv_mv_syntax.sv','last_ram.sv','motion_last.sv']
assert sha256((base/'inputs.sha256').read_bytes()).hexdigest()=='48b27c81d7db79479182c31ae7a0eb21516b1791c163572e43dac2b3e9c707c2'
manifest={name:h for h,name in (s.split() for s in (base/'inputs.sha256').read_text().splitlines())}
for name in files+['ingress_pair.sv']:
    p=base/'inputs'/name
    assert sha256(p.read_bytes()).hexdigest()==manifest['inputs/'+name]
    shutil.copyfile(p,d/name)
print(stage(d))
sim=(ROOT/'F/build/staged/rtl/pilot_scaler.sv').read_text()
(d/'SP512K.sv').write_text(sim[sim.rindex(chr(96)+'ifdef VERILATOR'):])
(d/'core.f').write_text('\n'.join(files+['SP512K.sv'])+'\n')
# Mirror the exact profile decision on the F requester in the direct lane.
assert "budget<=16'd3186; step_q12<=16'd7163;" in (d/'ingress_pair.sv').read_text()
(out/'core.sv').write_text(replace((old/'core.sv').read_text(),".budget(16'd3269)",".budget(16'd3186)"))
s=(old/'driver.cpp').read_text()
for a,b in [('header[2]','header[4]'),('fread(header,1,2,stdin)','fread(header,1,4,stdin)'),('got!=2','got!=4'),('d.key=header[0];','d.aq_mode=header[2]; d.cost_code=header[3]; d.key=header[0];')]:
    s=replace(s,a,b)
(out/'driver.cpp').write_text(s)
