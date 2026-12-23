"""Extend the physical E campaign without modifying the original runner or its receipt."""
from pathlib import Path
from hashlib import sha256
import json
ROOT=Path(__file__).resolve().parents[2]
b=ROOT/'E/build'
test=json.loads((ROOT/'E/results/paired-test.json').read_text())
for path,digest in test['files'].items():assert sha256((ROOT/path).read_bytes()).hexdigest()==digest
s=(b/'paired_capture.py').read_text()
s=s[:s.index('def trials(')]+'''def trials(full=False):
    for idx in list(SCENES)[:-1]:
        for h in (480,360):
            for interval in (60,90):yield Trial('boardE-gop'+str(interval),idx,h,30,90)
    yield Trial('boardE-live90','cam',480,30,960,True,True)
    if full:
        for r in SUITE:
            yield Trial('boardE-refresh-full',r['id'],480,30,int(r['frames']))

'''+s[s.index('from E.bench.key_policy'):]
s=s.replace('boardE-full','boardE-refresh-full')
s=s.replace("    cadence=KeyPolicy(period=rate,auto_cut=t.group=='boardE-cut')","""    interval=60 if t.group=='boardE-gop60' else 90
    detect=t.group in ('boardE-refresh-full','boardE-live90')
    cadence=KeyPolicy(period=interval,auto_cut=detect)""")
s=s.replace("    if t.group=='boardE-cut':assert stats['keys']==[0,30,45,75]","""    stats.update(period=interval,auto_cut=detect)
    assert stats['keys'][0]==0 and all(0<b-a<=interval for a,b in zip(stats['keys'],stats['keys'][1:]+[len(frames)]))
    if not detect:assert stats['keys']==list(range(0,len(frames),interval))""")
s=s.replace("    if a.variants:run.extend(variants())","    assert not a.variants").replace('86+16*a.full+128*a.variants','65+16*a.full')
s=s.replace('paired-test.json','cadence-test.json')
(b/'cadence_capture.py').write_text(s)
(b/'cadence_test.py').write_text((b/'paired_test.py').read_text().replace('paired_capture','cadence_capture').replace('paired-test.json','cadence-test.json'))
(b/'cadence_session.sh').write_text((b/'paired_session.sh').read_text().replace('paired_capture.py','cadence_capture.py'))
for filename in ('capture.py','test.py','session.sh'):
    s=(b/('cadence_'+filename)).read_text().replace('boardE-live90','boardE-retest-live90').replace('boardE-refresh-full','boardE-retest-full')
    s=s.replace('cadence_capture','retest_capture').replace('cadence-test.json','retest-test.json')
    if filename=='capture.py':
        s=s[:s.index('    for idx in list(SCENES)[:-1]:')]+s[s.index("    yield Trial('boardE-retest-live90'"):]
        s=s.replace('65+16*a.full','1+16*a.full')
        assert '1+16*a.full' in s and "detect=t.group in ('boardE-retest-full','boardE-retest-live90')" in s
    (b/('retest_'+filename)).write_text(s)
