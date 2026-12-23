"""Overlay F's codec and motion path on G's attached LPDDR4 port."""
import argparse
import json
import shutil
from hashlib import sha256
from pathlib import Path

HERE=Path(__file__).resolve().parent
DDR=HERE.parent
E=DDR.parent
O=E.parent
F=O/'F/build/staged/rtl'
G=O/'G/build/staged/rtl'
BUILD=HERE/'build'
def digest(p):
    return sha256(p.read_bytes()).hexdigest()

def sub(text,a,b):
    if text.count(a)!=1:
        raise ValueError(f'Expected one {a!r}')
    return text.replace(a,b)

def bridge():
    s=(DDR/'motion_axi.sv').read_text()
    s=sub(s,'    output logic [15:0] pair_requests,','    output logic pair_checks_ok,\n    output logic [15:0] pair_requests,')
    return sub(s,'    ddr_pair_order requests(', (HERE/'guard.svh').read_text()+'    ddr_pair_order requests(')

def ingress():
    f=(F/'ingress_pair.sv').read_text()
    g=(G/'ingress_pair.sv').read_text()
    a=f.index('    wire [3:0] selected;')
    b=f.index('    motion_last memory (',a)
    g=sub(g,'    last_axi memory (',f[a:b]+'''    wire pair_checks_ok;
    motion_axi memory (
        .motion_enable,.min_gain_per_sample(gain),.src_valid,.src_ready,.src_row,
        .selected,.baseline_sad,.best_sad,.selected_sad,
        .pair_checks_ok,.prediction_check(),.pair_requests(),.prediction_stalls(),''')
    g=sub(g,'    strip_store source (','''    strip_store source (
        .motion_enable(motion_enable && !key),.src_valid,.src_ready,.src_row,''')
    g=sub(g,'    fpv_last lane (','    fpv_last lane (.rate_hint,.selected,')
    g=sub(g,'write_check == check_q && (key || read_check == last_check)',
          'write_check == check_q && (key || pair_checks_ok)')
    for line in ['    logic [127:0] last_check;', '            last_check <= 0;', '                    last_check <= check_q;']:
        g=sub(g,line+'\n','')
    return g

def apply(rtl,sim=False):
    rtl=Path(rtl).resolve()
    if rtl in [F.resolve(), G.resolve()]: raise ValueError('Expected a COPY of G')
    proof=json.loads((HERE/'sources.json').read_text())
    for folder,key in [(F,'F'),(G,'G')]:
        for k,h in proof[key].items():
            if digest(folder/k)!=h: raise ValueError('unexpected '+str(folder/k))
    for k,h in proof['G'].items():
        if digest(rtl/k)!=h: raise ValueError('not a fresh G copy '+k)
    for k in ('aligned_sad.sv','motion_cache.sv'):
        if digest(F/k)!=proof['F'][k]: raise ValueError(k)
    codec=[n for n in (F/'rtl.f').read_text().splitlines()
           if n not in ('last_ram.sv','motion_last.sv','ingress_pair.sv','lpc7_encode.sv')]
    for n in codec: shutil.copyfile(F/n,rtl/n)
    (rtl/'ingress_pair.sv').write_text(ingress())
    (rtl/'motion_axi.sv').write_text(bridge())
    manifest=sub((G/'rtl.f').read_text(),'last_axi.sv\n','aligned_sad.sv\nmotion_cache.sv\nmotion_axi.sv\n')
    manifest=sub(manifest,'av1_fixed_tile.sv\n','fpv_mv_syntax.sv\nav1_fixed_tile.sv\n')
    if sim:
        manifest=manifest[:manifest.index('lpddr4_apb_init_debug.sv')]
    (rtl/'rtl.f').write_text(manifest)
    matched={}
    for k in codec:
        h=digest(rtl/k)
        if digest(F/k)!=h or k not in manifest.splitlines(): raise ValueError(k)
        matched[k]=h
    if {'last_axi.sv','last_ram.sv','motion_last.sv'} & set(manifest.splitlines()):
        raise ValueError('unexpected reference store')
    return dict(matched_F=matched,updated={k:digest(rtl/k) for k in ('motion_axi.sv','ingress_pair.sv','rtl.f')},
                path=str(rtl),physical_port=not sim)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('rtl',nargs='?')
    p.add_argument('--sim',action='store_true')
    args=p.parse_args()
    if args.sim:
        if args.rtl: p.error('--sim creates its own copy')
        rtl=BUILD/'rtl'
        shutil.copytree(G,rtl,dirs_exist_ok=True)
    else:
        if not args.rtl: p.error('supply path of a fresh G copy')
        rtl=args.rtl
    print(json.dumps(apply(rtl,args.sim),indent=2))
