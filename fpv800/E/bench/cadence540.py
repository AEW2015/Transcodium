"""Stage an independent 540p run with causal refresh and the same J bitstream."""
from pathlib import Path
from hashlib import sha256
import json
root=Path(__file__).resolve().parents[2]
b=root/'J/build'
receipt=json.loads((root/'J/results/paired-test.json').read_text())
for name,want in receipt['files'].items():assert sha256((root/name).read_bytes()).hexdigest()==want
policy=root/'J/bench/key_policy.py'
assert receipt['policy']==sha256(policy.read_bytes()).hexdigest()
new=policy.read_text().replace('((640,360),(854,480))','((640,360),(854,480),(960,540))')
new=new.replace('expected native 640x360 or 854x480','unsupported input size for cadence experiment')
(b/'cadence_policy.py').write_text(new)
s=(b/'paired_capture.py').read_text()
s=s[:s.index('def trials(')]+'''def trials(full=False):
    yield Trial('boardJ-live90','cam',540,30,960,True,False)
    if full:
        for r in SUITE:
            yield Trial('boardJ-full',r['id'],540,30,int(r['frames']))

from J.build.cadence_policy import KeyPolicy

'''+s[s.index('def input_record('):]
s=s.replace('boardJ-full','boardJ-refresh-full').replace('J/bench/key_policy.py','J/build/cadence_policy.py')
s=s.replace("    cadence=KeyPolicy(period=rate,auto_cut=t.group=='boardJ-cut')","    cadence=KeyPolicy(period=90,auto_cut=t.group!='mock')")
s=s.replace("    if t.group=='boardJ-cut':assert stats['keys']==[0,30,45,75]","""    stats.update(period=90,auto_cut=cadence.auto_cut)
    assert stats['keys'][0]==0 and all(0<b-a<=90 for a,b in zip(stats['keys'],stats['keys'][1:]+[len(frames)]))""")
s=s.replace('if a.variants:run.extend(variants())','assert not a.variants').replace('18+16*a.full','1+16*a.full')
assert 'cadence=KeyPolicy(period=90' in s
(b/'cadence_capture.py').write_text(s.replace('paired-test.json','cadence-test.json'))
s=(b/'paired_test.py').read_text().replace('paired_capture','cadence_capture').replace('bench/key_policy.py','build/cadence_policy.py')
s=s.replace('data=dict(policy=', '''for h,w in [(540,960),(480,854),(360,640)]:
    cadence=app.KeyPolicy(period=90,auto_cut=True)
    got=[]
    for j in range(200):
        key=cadence.select((w,h),bytes([40 if j<63 else 210])*(w*h*3//2))
        if key:got.append(j)
        cadence.accept((w,h),key)
    assert got==[0,63,153],got
data=dict(policy=''')
(b/'cadence_test.py').write_text(s.replace('paired-test.json','cadence-test.json'))
(b/'cadence_session.sh').write_text((b/'paired_session.sh').read_text().replace('paired_capture.py','cadence_capture.py'))
for filename in ('capture.py','test.py','session.sh'):
    s=(b/('cadence_'+filename)).read_text().replace('boardJ-live90','boardJ-retest-live90').replace('boardJ-refresh-full','boardJ-retest-full')
    s=s.replace('cadence_capture','retest_capture').replace('cadence-test.json','retest-test.json')
    (b/('retest_'+filename)).write_text(s)
