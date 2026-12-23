"""Same codec, motion, and source stripe as F, with G's LPDDR controller and store interface."""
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
subprocess.run([sys.executable,'-B',root/'E/ddr/matched/stage.py',target/'rtl'],check=True)
subprocess.run([sys.executable,"-B",root/"E/physical/io_override.py",target/"rtl"],check=True)
info={str(f.relative_to(target)):sha(f) for f in target.rglob('*') if f.is_file()}
for name in ('fpv_mv_syntax','motion_cache','aligned_sad','last_stream','av1_fixed_tile','av1_cdf_bank','fpv_last','strip_store'):
    assert info[f'rtl/{name}.sv']==sha(root/f'F/build/map/inputs/{name}.sv')
(here/'build/generation.json').write_text(json.dumps(info,indent=1))
