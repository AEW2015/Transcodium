"""Stage private post-D hardware sources. Verify exact baseline before generating."""
from pathlib import Path
from hashlib import sha256
import shutil,json,sys,subprocess
ROOT=Path(__file__).resolve().parents[1]
def sha(f):return sha256(f.read_bytes()).hexdigest()
def stage(target,mode='skip',threshold=2):
    target=Path(target).resolve()
    baseline=ROOT/'D/build'
    manifest=baseline/'map/inputs.sha256'
    assert sha(manifest)=='f5ec6bbaf47ee2bf2048ee131d9d74f7131281b694d91a54a32b5aca320caada'
    dest=target/'build/staged'
    assert dest.parent.parent.parent==ROOT and target.name in ('E','F','G','H')
    for part in ['rtl','fpga']:
        shutil.copytree(baseline/'staged'/part,dest/part,dirs_exist_ok=True)
    rtl=dest/'rtl'
    old={}
    for line in manifest.read_text().splitlines():
        h,n=line.split(); path=manifest.parent/n
        assert sha(path)==h
        if n.endswith('.sv') and path.name not in ('pcie_ep.sv','pll_250.sv'):
            assert sha(rtl/path.name)==h
            old[path.name]=h
    def apply(name,*args):
        subprocess.run([sys.executable,'-B',ROOT/'E'/name/'stage.py',rtl,*map(str,args)],check=True)
    apply('skip')
    if mode=='motion':
        apply('motion','--threshold',threshold)
        apply('vectors')
    else:assert mode=='skip'
    changes={p.name:sha(p) for p in rtl.glob('*.sv') if p.name in old or p.name in (rtl/'rtl.f').read_text().splitlines() if old.get(p.name)!=sha(p)}
    info=dict(arch=target.name,mode=mode,threshold=threshold if mode=='motion' else None,baseline=sha(manifest),changes=changes)
    (target/'build/generation.json').write_text(json.dumps(info,indent=1))
    print(json.dumps(info))
if __name__=='__main__':stage(ROOT/'E')
