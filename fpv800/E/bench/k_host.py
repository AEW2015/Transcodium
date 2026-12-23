"""Prepare the multi-size adapter around K's reviewed requester fixture."""
import sys,shutil,re
from stage import stage,ROOT
base=ROOT/'K'
verify=base/'verify'
(verify/'build').mkdir(exist_ok=True)
shutil.copyfile(ROOT/'E/verify/build/libcheck.so',verify/'build/libcheck.so')
for src in ('check_last.py','camera_fixture.py','check_camera.py','requester_capture.py'):
    s=(ROOT/'G/verify'/src).read_text().replace('lpc7g','lpc7k')
    s=re.sub(r'\bG\b','K',s).replace('E/ddr/matched/build/shared-K','J/ddr/build')
    s=s.replace('((640,360),(854,480))','((640,360),(854,480),(960,540),(1280,720),(1920,1080))').replace('profile=int(h==480)','profile=(360,480,540,720,1080).index(h)')
    if src=='camera_fixture.py':s=s.replace('(360,480)','(360,480,540,720,1080)')
    (verify/src).write_text(s)
stage('K')
for p in (base/'build').glob('paired_*'):
    if p.suffix not in ('.py','.sh'):continue
    s=p.read_text().replace('D.fast.pack','E.fast.pack').replace('D/fast/','E/fast/').replace('review/audit.py','G/audit.py')
    if p.name=='paired_capture.py':
        s=s.replace('from C.bench.full import SUITE','from C.bench.full import SUITE\nfrom J.ddr.telemetry import snapshot')
        s=s.replace('        output.write(packet)','''        if fd>=0:telemetry=snapshot(fd,sub,frames[-1]["generation"] if j else None)
        else:telemetry={}
        output.write(packet)''').replace('last_check128=check))','last_check128=check,**telemetry))')
        s=s[:s.index('    for idx in SCENES:')]+'''    assert not full
    for idx in SCENES:
        for h in (480,360,540,720,1080):yield Trial('boardK',idx,h)
    for j,h in enumerate((480,360,540,720,1080),1):
        yield Trial(f'boardK-live{j}','cam',h,30,960,True,h==480)

'''+s[s.index('def variants():'):]
        s=s.replace('assert len(run)==(16 if a.only_full else 86+16*a.full+128*a.variants)','assert len(run)==90 and not a.variants and not a.full')
        s=s.replace('assert native==convert(frame,w,h)','assert bytes(native)==bytes(convert(frame,w,h))')
    if p.name=='paired_test.py':s=s.replace('for h in (480,360):','for h in (480,360,540,720,1080):')
    if p.name=='paired_submit.py':s=s.replace('if self.prep is None:return convert(frame,self.w,self.h)','if self.prep is None:return memoryview(convert(frame,self.w,self.h)).cast("B")').replace('if self.prep is None:return convert(raw,self.w,self.h)','if self.prep is None:return memoryview(convert(raw,self.w,self.h)).cast("B")')
    p.write_text(s)
