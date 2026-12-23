"""Multiple native formats through 1080p, with G's LPDDR controller and store interface."""
from pathlib import Path
import json,shutil,sys,subprocess
from hashlib import sha256
here=Path(__file__).resolve().parent
root=here.parent
src=root/'G/build/staged'
target=here/'build/staged'
def sha(p):return sha256(p.read_bytes()).hexdigest()
for name,h in json.loads((src.parent/'generation.json').read_text()).items():
    assert sha(src/name)==h
shutil.copytree(src,target,dirs_exist_ok=True)
subprocess.run([sys.executable,'-B',root/'J/ddr/stage.py',target/'rtl','--in-place'],check=True)
subprocess.run([sys.executable,"-B",root/"E/physical/io_override.py",target/"rtl"],check=True)
info={str(f.relative_to(target)):sha(f) for f in target.rglob('*') if f.is_file()}
for name in ('last_stream','av1_fixed_tile','av1_cdf_bank','fpv_last'):
    assert info[f'rtl/{name}.sv']==sha(root/f'G/build/map2/inputs/{name}.sv')
(here/'build/generation.json').write_text(json.dumps(info,indent=1))
