"""Require the original board controls and the exact frozen encoder delta plus all physical reports."""
from cad import ROOT,N,ROUTES,manifest,digest
from pathlib import Path
import json,argparse,sys,subprocess
def main():
    assert __debug__
    ap=argparse.ArgumentParser()
    ap.add_argument('--map',required=True,type=Path)
    args,others=ap.parse_known_args()
    mapping=args.map.resolve()
    a=mapping.parent.parent.name
    assert a in ('F','H') and mapping.parent==ROOT/a/'build' and mapping.name.startswith('map_')
    spec=N/'cad'/a/mapping.name[4:]/'candidate.json'
    d=json.loads(spec.read_text())
    old=mapping.parent/ROUTES[a][0]
    assert d['a']==a and d['baseline']==digest(old/'inputs.sha256')
    controls=manifest(old); new=manifest(mapping)
    assert new==d['expected'] and controls.keys()==new.keys()
    delta={k for k in new if new[k]!=controls[k]}
    extras=set()
    if d['tag']=='bar':
        assert a=='F' and mapping.name=='map_bar'
        assert new['inputs/dma_bench_wide.sv']=='6e6b53164c747d6d105c52f0c08e423c76b3b9a3aa0441ef5f5d3fa12ac009fa'
        extras={'inputs/dma_bench_wide.sv'}
        assert extras<=delta
    if d['tag']=='fine':
        assert a=='H' and mapping.name=='map_fine'
        extras={'inputs/'+n+'.sv' for n in ('av1_cdf_bank','av1_residual_tile','fpv_mv_syntax')}
        assert extras<=delta
    assert delta==set(d['modified']) and delta and delta<=extras|{'inputs/'+n+'.sv' for n in (
        'ingress_pair','motion_cache','motion_axi' if a=='H' else 'motion_last','aligned_sad','last_stream','last_worker','fpv_last')}
    if a=='H':
        from G.audit import controls as original
        reference=original(old)
        gate=ROOT/'E/physical/report.py'
    else:
        reference=dict(arch=a,sha256=d['baseline'])
        gate=N/'astra/bar/review_f.py' if d['tag']=='bar' else ROOT/'review/audit.py'
    check=subprocess.run([sys.executable,'-B',gate,*sys.argv[1:]],stdout=subprocess.PIPE)
    r=json.loads(check.stdout)
    r['next']=dict(original=reference,changes=sorted(delta),map=digest(mapping/'inputs.sha256'),candidate=digest(spec))
    print(json.dumps(r,indent=2))
    return check.returncode or int(bool(r['issues']))
if __name__=='__main__':sys.exit(main())
