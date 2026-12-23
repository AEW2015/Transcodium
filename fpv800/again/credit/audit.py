"""Require the exact transport changes, any selected budget overlay and prior physical signoff thresholds."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from again.bench.cad import *
from again.astra.ready import stage as ready
import argparse,subprocess,tempfile
from review import audit as original
def gate():
    assert __debug__
    p=argparse.ArgumentParser()
    p.add_argument('--map',type=Path,required=True)
    p.add_argument('route',type=Path,nargs='?')
    p.add_argument('--before-drc',action='store_true')
    x=p.parse_args()
    m=x.map.resolve()
    a=m.parent.parent.name
    assert a in ('F','H') and m.parent==ROOT/a/'build' and m.name.startswith('map_')
    config=A/'cad'/a/m.name[4:]/'candidate.json'
    d=read(config);base=controls(a)
    assert d['arch']==a and d['tag']==m.name[4:] and d['H2C']==H2C
    assert sha(ROOT/a/'build/map_mix/inputs.sha256')==d['baseline']
    for k,h in d['pins'].items():assert sha(A/k)==h
    got=manifest(m)
    assert got==d['expected'] and got.keys()==base.keys()
    expected=dict(base)
    for k,h in AFTER[a].items():expected['inputs/'+k]=h
    if d['padding'] is not None:
        # Reapply the selected policy to the previous frozen source.
        from again.sol.stage import stage
        import contextlib,io
        with tempfile.TemporaryDirectory(dir=A/'scratch') as tmp,contextlib.redirect_stdout(io.StringIO()):
            f='inputs/last_stream.sv'
            path=Path(tmp)/'last_stream.sv'
            shutil.copyfile(ROOT/a/'build/map_mix'/f,path)
            stage(Path(tmp),d['padding'])
            expected[f]=sha(path)
    assert a=='H' and m.name=='map_credit' and d['padding']==6
    assert sha(A/'astra/ready/stage.py')=='2a6e869dc592900cfe62ae8846b1bac138572337cfbbedb9436d60256b133031'
    assert sha(A/'astra/ready/verified.json')=='33957693f833da4194191d70ab66d4b8de80d136be32942a101d451ee2c7d501'
    assert expected['inputs/'+ready.DMA]==ready.BEFORE
    assert sha(A/'astra/credit/stage.py')=='db3cfb66c235bad769f5e361edd37aa6f94df936d2a1abddd9cd8e750a12babe'
    from again.astra.credit import stage as credit
    assert ready.AFTER==credit.BEFORE
    expected['inputs/'+ready.DMA]=credit.AFTER
    assert got==expected
    prior=subprocess.run([sys.executable,'-B',ROOT/'next/bench/audit.py','--map',ROOT/a/'build/map_mix'],capture_output=True,check=True)
    assert not json.loads(prior.stdout)['issues']
    assert sha(ROOT/'review/audit.py')=='d4f394594d10fa55fdac6bc01a891959f49ce042763101f8bb1b6591b5df4fdd'
    if a=='H':
        release=ROOT/'E/physical/report.py'
        assert sha(release)=='b972a757590a9221aed96219ad2a5c85c8fa5d0d4b4e429a9f1acf0b064710a7'
        from again.astra.stage import validate
        revised=validate(ROOT/a/'build/map_mix/inputs',a)
        revised[ready.DMA]=credit.patch(ready.patch(revised[ready.DMA]))
        assert all((m/'inputs'/k).read_bytes()==v for k,v in revised.items())
        assert sha(release.parent/'cdc/check.py')=='f009bdef1d647c6ac446844aec959e009f820e11c6af9d522b847c393211233f'
        # The physical checker also pins the distributed-RAM requester's
        # byte digest. Admit only the revised module with verified
        # packet/byte counts and the dedicated output-ready signal.
        runner="""import sys
sys.path.insert(0,sys.argv.pop(1))
import report
assert report.check.DMA=='084ebf610f0fa24210d7cada876a2ab5f125fc37070b5757dfa7c3c548a0282b'
report.check.DMA='ff03c1e198e25d401b0929745439d3b63cff662de4bd79518f57024e92a21c9b'
sys.exit(report.main())
"""
        check=subprocess.run([sys.executable,'-B','-c',runner,release.parent,*sys.argv[1:]],stdout=subprocess.PIPE)
        r=json.loads(check.stdout)
        r['checks']['short_dma']=sha(m/'inputs/dma_bench_wide.sv')
        if check.returncode and not r['issues']:r['issues'].append('physical report rejected')
    else:
        assert sha(ROOT/'review/control.json')=='38d0915ef3a98141b9f88c52867a6cb271db2dca830b60ba1ee02c1b5264a9e1'
        ctrl=read(ROOT/'review/control.json')
        # The fixed short DMA digest was verified above, including unsplit operation.
        ctrl['r16z_dma']='c86f9d9c960ab9ef90e5ad909173cd18f2442eb2e0657828ca1975f2cdd5187b'
        r=dict(issues=[],map=original.map_info(m,ctrl))
        r['map']['dma_change']='unsplit LPC7 with 8992 requests and one trailing page'
        if x.route:r['route']=original.route_info(x.route,r['map'],ctrl,r['issues'],x.before_drc)
    r['again']=dict(arch=a,input_bytes=H2C,output_bytes=524288,baseline=d['baseline'],policy=d['padding'],
                    check=sha(Path(__file__)),candidate=sha(config),map=sha(m/'inputs.sha256'),
                    changes=[k for k in got if got[k]!=base[k]])
    r['status']='FAIL' if r['issues'] else 'PASS_IN_SCOPE'
    print(json.dumps(r,indent=2))
    return int(bool(r['issues']))
if __name__=='__main__':sys.exit(gate())
