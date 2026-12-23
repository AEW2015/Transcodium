"""Match the revised telemetry RTL against pre-existing requester, decoder and camera evidence."""
import subprocess,json,sys,tempfile
from prepare import ROOT,sha,patch
from pathlib import Path
def verify(a,dma=False):
    base=ROOT/a
    build=base/('build/sim-dma' if dma else 'build/sim-release')
    fixture=base/'verify/build'
    prior=json.loads((base/'verify/results.json').read_text())
    binary=build/'obj/Vprobe'
    for data,cwd in [('monitor',build),('sources',build/'rtl'),('binary',build)]:
        subprocess.run(['sha256sum','--quiet','--check',build/f'{data}.sha256'],cwd=cwd,check=True)
    original=ROOT/('J/ddr/build' if a=='K' else 'E/ddr/matched/build/shared-H')
    assert sha(original/'obj/Vprobe')==prior['binary']
    from monitor import align
    for f in (original/'verify').iterdir():
        if dma and f.name=='requester.cpp':
            assert align(f.read_text())==(build/'verify'/f.name).read_text()
        else:assert sha(f)==sha(build/'verify'/f.name)
    inputs={}
    for f,h in prior['shared'].items():
        p=build/'rtl'/f
        assert sha(original/'rtl'/f)==h
        if f=='dma_bench_wide.sv':
            released=base/'build/sim-release/rtl'/f
            assert released.read_text()==patch(original/'rtl'/f)
            if dma:
                sys.path.insert(0,str(ROOT))
                from E.physical.dma.stage import patch as optimize
                assert p.read_text()==optimize(released)
            else:assert p==released
        else:assert sha(p)==h
        inputs[f]=sha(p)
    proofs=[]
    for d in sorted(fixture.glob('camera-*')):
        h=int(d.name.split('-')[1])
        with tempfile.TemporaryDirectory(dir=build) as td:
            t=Path(td)
            transcript=(d/'transcript.log').read_text()
            ids=[s.split()[1] for s in transcript.splitlines() if s.startswith('PASS ')]
            assert len(ids)==5
            cmd=[binary]
            for i,fid in enumerate(ids):cmd.extend([d/f'{i}.tiled',t/f'{i}.env','0x'+fid,'0'])
            r=subprocess.run(cmd,capture_output=True,text=True,timeout=720)
            assert r.returncode==0,r.stderr[-410:]
            assert r.stderr==transcript,(r.stderr[:170],transcript[:170])
            for i in range(5):
                for suffix in ('env','env.last'):
                    assert sha(t/f'{i}.{suffix}')==sha(d/f'{i}.{suffix}')
            proofs.append(dict(height=h,pictures=len(ids),transcript=sha(d/'transcript.log'),obu=sha(d/'stream.obu')))
            print(a,h,'passed',flush=True)
    assert len(proofs)==(5 if a=='K' else 2)
    result=dict(status='PASS',binary=sha(binary),controls=sha(base/'verify/results.json'),shared=inputs,checks=proofs)
    (base/('results/dma.json' if dma else 'results/release.json')).write_text(json.dumps(result,indent=2))
if __name__=='__main__': verify(sys.argv[1],'--dma' in sys.argv)
