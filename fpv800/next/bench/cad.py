"""Private copies of signed-off source sets. Preserve the original clock, PHY, PCIe and placement files."""
import sys,re,json,subprocess,shutil
from pathlib import Path
from hashlib import sha256
BASE=Path(__file__).resolve().parent;N=BASE.parent;ROOT=N.parent
sys.path.insert(0,str(ROOT))
from G.audit import manifest
from duel.common import ROUTES,digest
def prepare(a,name,motion=True,aq='bypass'):
    assert a in ('F','H') and re.fullmatch('[a-zA-Z0-9_]+',name)
    arch=ROOT/a;b=arch/'build'
    stage=N/'cad'/a/name
    old=b/ROUTES[a][0]
    known=manifest(old)
    target=b/('map_'+name)
    assert not target.exists()
    rtl=stage/'rtl'
    stage.mkdir(parents=True)
    shutil.copytree(old/'inputs',rtl)
    shutil.copytree(b/'staged/fpga',stage/'fpga')
    assert digest(stage/'fpga/map.tcl')==known['map.tcl']
    fixed=['board_top.sv','bridge_top.sv','dma_bench_wide.sv','pll_250.sv','pcie_ep.sv','dma_bar.sv','dma_bench.sv','tlp_gearbox.sv']
    files=(rtl/'sources.f').read_text().splitlines()
    assert files[:8]==fixed
    (rtl/'rtl.f').write_text('\n'.join(files[8:])+'\n')
    if motion:
        from next.sol.stage import stage as patch
        patch(rtl)
    if aq!='bypass':
        from next.astra.overlay import apply
        apply(rtl,aq)
    extras=set()
    if name=='bar':
        assert a=='F' and aq=='runtime' and motion
        from next.astra.bar.stage import apply as predecode
        predecode(rtl)
        assert digest(rtl/'dma_bench_wide.sv')=='6e6b53164c747d6d105c52f0c08e423c76b3b9a3aa0441ef5f5d3fa12ac009fa'
        extras={'inputs/dma_bench_wide.sv'}
    if name=='fine':
        assert a=='H' and aq=='runtime' and motion
        t=N/'terra'
        subprocess.run(['sha256sum','--check','--quiet','two.sha256'],cwd=t,check=True)
        subprocess.run([sys.executable,'-B',t/'two.py',rtl],check=True)
        prev=json.loads((N/'cad/H/mix/candidate.json').read_text())['expected']
        checks={}
        for row in (t/'build/mixtwo/inputs.sha256').read_text().splitlines():
            h,file=row.split()
            if file in ('fast.sv','driver.cpp','port.hpp'):continue
            assert digest(rtl/file)==h
            checks['inputs/'+file]=h
        assert len(checks)==22
        assert all((checks.get(k) or prev[k])==digest(rtl/Path(k).name) for k in prev if k.startswith('inputs/'))
        extras={'inputs/'+n+'.sv' for n in ('av1_cdf_bank','av1_residual_tile','fpv_mv_syntax')}
    saved={k:digest(rtl/Path(k).name) if k.startswith('inputs/') else known[k] for k in known}
    modified={k for k in known if saved[k]!=known[k]}
    assert modified and modified<=extras|{'inputs/'+n+'.sv' for n in ('motion_axi','motion_last','aligned_sad','motion_cache','ingress_pair','last_worker','last_stream','fpv_last')}
    print('CHANGES',modified,flush=True)
    for job in ['route','finish']:
        s=(arch/(job+'.sh')).read_text()
        assert s.count('cd "$(dirname "$0")"')==1
        s=s.replace('cd "$(dirname "$0")"',f'cd "{arch}"')
        check='../review/audit.py' if a=='F' else '../G/audit.py'
        assert s.count(check)==1
        s=s.replace(check,'../next/bench/audit.py')
        (stage/(job+'.sh')).write_text(s)
    data=dict(a=a,tag=name,baseline=digest(old/'inputs.sha256'),motion=motion,aq=aq,expected=saved,modified=sorted(modified))
    (stage/'candidate.json').write_text(json.dumps(data,indent=2)+'\n')
if __name__=='__main__':prepare(sys.argv[1],sys.argv[2],sys.argv[3]=='motion',sys.argv[4])
