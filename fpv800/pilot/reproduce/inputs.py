"""Stage the frozen FPGA inputs without changing anything in the checkout."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PILOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get('FPV800_CACHE', Path.home()/'.local/share/transcodium/fpv800-radio-v1')).resolve()
SEEDS = {'F': 7, 'H': 3}
VENDOR = {'pcie_ep.sv', 'pll_250.sv', 'lpddr4_mc.sv'}
FIXED = ('board_top.sv bridge_top.sv dma_bench_wide.sv pll_250.sv pcie_ep.sv '
         'dma_bar.sv dma_bench.sv tlp_gearbox.sv').split()

def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()

def check(ok, why):
    if not ok:
        raise ValueError(str(why))

def design(a):
    return PILOT/'cad'/a/'radio'

def expected(a):
    return json.loads((design(a)/'candidate.json').read_text())['expected']

def golden(a):
    return next(r['bitstream'] for r in json.loads(
        (PILOT/'results/final_hardware.json').read_text()) if r['arch']==a)

def freeze():
    """Import the signed-off private inputs only from the original bench."""
    selected = {}
    for a, seed in SEEDS.items():
        build = PILOT.parent/a/'build'
        for f in VENDOR:
            if 'inputs/'+f in expected(a):
                selected[a+'/'+f] = (build/'map_radio/inputs'/f, expected(a)['inputs/'+f])
        selected[a+'/tested.bit'] = (build/f'radio{seed}/routed.bit', golden(a))
    for file, digest in selected.values():
        check(sha(file)==digest, f'Signoff mismatch {file}')
    DATA.mkdir(mode=0o700,parents=True,exist_ok=False)
    for name,(file,digest) in selected.items():
        path=DATA/name
        path.parent.mkdir(mode=0o700,exist_ok=True)
        shutil.copyfile(file,path)
        path.chmod(0o600)
        check(sha(path)==digest,path)
    print('Frozen private inputs and measured bitstreams in',DATA)

def verify_inputs(a, stage, regenerated=False):
    rtl = stage/'rtl'
    sources = FIXED + (rtl/'rtl.f').read_text().splitlines()
    files = {'map.tcl':stage/'fpga/map.tcl', 'inputs/bridge.pdc':rtl/'bridge.pdc',
             'inputs/clocks.ldc':stage/'fpga/clocks.ldc'}
    for name in sources:
        files['inputs/'+name]=stage/('ip' if name in ('pcie_ep.sv','pll_250.sv') else 'rtl')/name
    observed={k:sha(path) for k,path in files.items()}
    observed['inputs/sources.f']=hashlib.sha256(('\n'.join(sources)+'\n').encode()).hexdigest()
    target=expected(a)
    check(observed.keys()==target.keys(), 'source list differs from release')
    changes=[k for k,v in observed.items() if target[k]!=v]
    allowed={'inputs/pcie_ep.sv','inputs/lpddr4_mc.sv'} if regenerated else set()
    check(not set(changes)-allowed, f'{a} input mismatch: {changes}')
    (stage/'staged.json').write_text(json.dumps(observed,sort_keys=True,indent=2)+'\n')
    subprocess.run(['bash','fpga/build.sh','preflight','--ip-dir','ip'],cwd=stage,check=True)
    print(a, len(observed),'inputs checked. Regenerated differences:',changes,flush=True)

def stage_inputs(opts):
    if opts.generate:
        cmd=[sys.executable,'-B',str(PILOT/'ip/generate.py'),'--pcie',opts.pcie,'--out',opts.out/'inputs',
             '--design',opts.design]
        if 'H' in opts.designs:
            cmd.extend(['--lpddr4',opts.lpddr4])
        if opts.image:
            cmd.extend(['--docker',opts.image])
        subprocess.run(cmd,check=True)
    else:
        for a in opts.designs:
            dest=opts.out/'inputs'/a
            for folder in ('fpga','rtl'):
                shutil.copytree(design(a)/folder,dest/folder,ignore=shutil.ignore_patterns(
                    *VENDOR,'build','ip','__pycache__'))
            (dest/'ip').mkdir()
            for f in VENDOR:
                if 'inputs/'+f not in expected(a):
                    continue
                file=DATA/a/f
                check(file.is_file(),f'Missing {file}. Supply the private cache or use --generate.')
                shutil.copyfile(file,dest/('rtl' if f=='lpddr4_mc.sv' else 'ip')/f)
    for a in opts.designs:
        verify_inputs(a,opts.out/'inputs'/a,opts.generate)

