"""Prepare two identical 30 Hz campaigns with the correct adapter for each image."""
from pathlib import Path
import sys,subprocess
ROOT=Path(__file__).resolve().parents[2]
C=ROOT/'C';D=ROOT/'D'
for cmd in ('ram_gen','direct_gen'):
    subprocess.run([sys.executable,'-B',C/'bench'/f'{cmd}.py'],check=True)
for variant in (sys.argv[1:] or 'CD'):
    assert variant in ('C','D')
    b=ROOT/variant/'build'
    main=(C/'build/direct_capture.py').read_text()
    submit=(C/'bench/direct_submit.py').read_text()
    # Common DMA ABI. Only the padding distribution and returned envelope change.
    if variant=='D':
        submit=submit.replace('HostArea480,convert,mod','HostArea480,convert\nfrom D import lpc7d as mod').replace('from C.fast','from D.fast')
        main=main.replace('from C import lpc7c','from D import lpc7d').replace("f'C-{self.height}", "f'D-{self.height}").replace("arch='C'","arch='D'").replace("'C/fast/build","'D/fast/build")
    (b/'paired_submit.py').write_text(submit)
    main=main.replace('from C.bench.direct_submit','from '+variant+'.build.paired_submit')
    group='boardD' if variant=='D' else 'confirmC-fast'
    main=main.replace('confirmC-direct',group+'-live')
    begin=main.index('def trials(full=False):')
    end=main.index('def input_record',begin)
    main=main[:begin]+'''def trials(full=False):
    for idx in SCENES:
        for h in (480,360):yield Trial('GROUP',idx,h)
    for j,h in enumerate([480,360,480],1):
        yield Trial(f'GROUP-live{j}','cam',h,30,960,True,h==480)
    for j,idx in enumerate(list(SCENES)[:-1]):
        for h in ((360,480) if j%2==0 else (480,360)):
            yield Trial('GROUP-extended',idx,h,30,90)
    
'''.replace('GROUP',group)+main[end:]
    main=main.replace("        sub=direct.submit(fd,raw,fid)", "        packed_start=time.monotonic_ns()\n        sub=direct.submit(fd,raw,fid)")
    main=main.replace("requests=1,dma_ms=", "pack_start_ns=packed_start,requests=1,dma_ms=")
    main=main.replace("adapter=sha(Path(mod.__file__))","adapter=sha(Path(mod.__file__)),runner=sha(Path(__file__)),transfer=sha(Path(__file__).with_name('paired_submit.py')),tiler=sha(ROOT/'"+variant+"/fast/build/tiler.so')")
    main=main.replace("        verify_inputs(run)","        assert len(run)==69\n        verify_inputs(run)")
    main=main.replace('        verify_inputs(run)', '''        receipt=json.loads((ROOT/'DESIGN/results/paired-test.json').read_text())
        assert receipt['status']=='PASS'
        for f,sha256 in receipt['files'].items():
            assert sha(ROOT/'DESIGN'/f)==sha256, f
        verify_inputs(run)'''.replace('DESIGN',variant))
    if variant=='D':
        main=main.replace('def input_record(t):',"""    for g in ('boardD-key1','boardD-key6','boardD-key15','boardD-repair'):
        for idx in list(SCENES)[:-1]:
            yield Trial(g,idx,480)
    yield Trial('boardD-cut','01',480,30,90)

from D.bench.key_policy import profile,events

def input_record(t):""").replace('key=j%rate==0','key=cadence.select((w,h),**events(t.group,j))').replace('assert len(run)==69','assert len(run)==134')
        main=main.replace('    if t.live:\n        wall=',"""    stats['keys']=[v['frame'] for v in frames if v['key']]
    if t.live:
        wall=""")
        main=main.replace('    frames=[]','    cadence=profile(t.group,rate)\n    frames=[]')
        main=main.replace('        output.write(packet)', '        cadence.accept((w,h),key)\n        output.write(packet)')
        main=main.replace("    stats['keys']=","    stats['policy_sha256']=sha(ROOT/'D/bench/key_policy.py')\n    stats['keys']=")
        test_guard="        assert receipt['policy']==sha(ROOT/'D/bench/key_policy.py')"
        main=main.replace("        assert receipt['status']=='PASS'", "        assert receipt['status']=='PASS'\n"+test_guard)
    (b/'paired_capture.py').write_text(main)
    session=(C/'build/direct_session.sh').read_text().replace('session-direct$arch-','session-paired$arch-').replace('C/build/direct_capture.py',variant+'/build/paired_capture.py')
    if variant=='D':session=session.replace('arch=${1:?C}','arch=${1:?D}').replace('[[ $arch == C ]]','[[ $arch == D ]]')
    (b/'paired_session.sh').write_text(session)
    test=(C/'bench/direct_test.py').read_text().replace('from C.build import direct_capture','from '+variant+'.build import paired_capture')
    test=test.replace('from check_last import check_scene','from '+variant+'.verify.check_last import check_scene')
    test=test.replace("from test_cli import Camera,capture,COUNT,SELECT,SOURCE","sys.path.insert(0,str(C.parent/'C/verify'))\nfrom test_cli import Camera,capture,COUNT,SELECT,SOURCE")
    test=test.replace("C/'bench/direct_submit.py'","C/'build/paired_submit.py'").replace("C/'build/direct_capture.py'","C/'build/paired_capture.py'").replace("C/'results/direct-test.json'","C/'results/paired-test.json'")
    if variant=='D':test=test.replace("C/'fast/tiler.cpp'","C/'verify/results.json'")
    if variant=='D':test=test.replace("data=dict(status=", "data=dict(policy=app.sha(C/'bench/key_policy.py'),status=")
    (b/'paired_test.py').write_text(test)
