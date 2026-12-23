"""LPDDR4 with the same zero-motion encoder as E, after validating E's mapped sources."""
from pathlib import Path
import shutil,json,sys,subprocess
from hashlib import sha256
here=Path(__file__).resolve().parent
e=here.parent/'E'
stage=here/'build/staged'
def sha(p):return sha256(p.read_bytes()).hexdigest()
p=e/'build/map/inputs.sha256'
assert sha(p)=='6076ef5d08695f1ca122872fc41950df811221308ba9efe8b5e209c6c3b85c79'
shutil.copytree(e/'build/staged',stage,dirs_exist_ok=True)
rtl=stage/'rtl'
for line in p.read_text().splitlines():
    h,n=line.split()
    assert sha(p.parent/n)==h
    if n.endswith('.sv') and Path(n).name not in ('pcie_ep.sv','pll_250.sv'):
        assert sha(rtl/Path(n).name)==h
for part in ('adapter','physical'):
    subprocess.run([sys.executable,'-B',e/part/'stage.py',rtl]+(['--shared-clock','--strict-pdc'] if part=='physical' else []),check=True)
info={str(f.relative_to(stage)):sha(f) for f in stage.rglob('*') if f.is_file()}
(here/'build/generation.json').write_text(json.dumps(info,indent=1))
