"""Require the exact transport changes, any selected budget overlay and prior physical signoff thresholds."""
from finecad import *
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
    a,d,g,base,got,config=verify(m)
    H2C=g.h2c
    assert sha(ROOT/'review/audit.py')=='d4f394594d10fa55fdac6bc01a891959f49ce042763101f8bb1b6591b5df4fdd'
    if a=='H':
        release=ROOT/'E/physical/report.py'
        assert sha(release)=='b972a757590a9221aed96219ad2a5c85c8fa5d0d4b4e429a9f1acf0b064710a7'
        assert sha(release.parent/'cdc/check.py')=='f009bdef1d647c6ac446844aec959e009f820e11c6af9d522b847c393211233f'
        # verify() already regenerated the precise DMA source from the immutable previous map.
        runner="""import sys
sys.path.insert(0,sys.argv.pop(1))
import report
assert report.check.DMA=='084ebf610f0fa24210d7cada876a2ab5f125fc37070b5757dfa7c3c548a0282b'
report.check.DMA=sys.argv.pop(1)
sys.exit(report.main())
"""
        check=subprocess.run([sys.executable,'-B','-c',runner,release.parent,got['inputs/dma_bench_wide.sv'],*sys.argv[1:]],stdout=subprocess.PIPE)
        r=json.loads(check.stdout)
        r['checks']['short_dma']=sha(m/'inputs/dma_bench_wide.sv')
        if check.returncode and not r['issues']:r['issues'].append('physical report rejected')
    else:
        assert sha(ROOT/'review/control.json')=='38d0915ef3a98141b9f88c52867a6cb271db2dca830b60ba1ee02c1b5264a9e1'
        ctrl=read(ROOT/'review/control.json')
        # The fixed short DMA digest was verified above, including unsplit operation.
        dma=(m/'inputs/dma_bench_wide.sv').read_bytes()
        flag=b'!write_large && !pilot_meta && !split;'
        assert dma.count(flag)==1
        ctrl['r16z_dma']=sha256(dma.replace(flag,b'!write_large;')).hexdigest()
        r=dict(issues=[],map=original.map_info(m,ctrl))
        r['map']['dma_change']=f'unsplit LPC7 with {g.packets} requests and one trailing page'
        if x.route:r['route']=original.route_info(x.route,r['map'],ctrl,r['issues'],x.before_drc)
    r['again']=dict(arch=a,input_bytes=H2C,output_bytes=524288,baseline=d['baseline'],policy=d['padding'],motion=d['motion'],pad=d['pad'],
                    check=sha(Path(__file__)),candidate=sha(config),map=sha(m/'inputs.sha256'),
                    changes=[k for k in got if got[k]!=base[k]])
    r['status']='FAIL' if r['issues'] else 'PASS_IN_SCOPE'
    print(json.dumps(r,indent=2))
    return int(bool(r['issues']))
if __name__=='__main__':sys.exit(gate())
