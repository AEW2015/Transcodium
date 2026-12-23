"""Recheck the strongest 480p selector from the one-second screen on complete files."""
from hashlib import sha256
from pathlib import Path
import json
root=Path(__file__).resolve().parents[2]
b=root/'F/build'
old=json.loads((root/'F/results/paired-test.json').read_text())
for name,want in old['files'].items():assert sha256((root/name).read_bytes()).hexdigest()==want
assert old['policy']==sha256((root/'F/bench/key_policy.py').read_bytes()).hexdigest()
s=(b/'paired_capture.py').read_text()
s=s[:s.index('def trials(')]+'''def trials(full=False):
    yield Trial('boardF-live90','cam',480,30,960,True,True)
    if full:
        for r in SUITE:
            for kind in ('tuned','refresh'):
                yield Trial('boardF-'+kind+'-full',r['id'],480,30,int(r['frames']))

'''+s[s.index('from F.bench.key_policy import KeyPolicy'):]
s=s.replace('self.group=="boardF-full"', 'self.group.endswith("-full")').replace("t.group=='boardF-full'","t.group.endswith('-full')")
s=s.replace("    cadence=KeyPolicy(period=rate,auto_cut=t.group=='boardF-cut')","""    detect=t.group in ('boardF-refresh-full','boardF-live90')
    cadence=KeyPolicy(period=90 if detect else rate,auto_cut=detect)""")
s=s.replace("    gain=int(t.group.split('-mv')[1]) if '-mv' in t.group else 0","    gain=0 if t.group=='mock' else 9")
s=s.replace("    if t.group=='boardF-cut':assert stats['keys']==[0,30,45,75]","""    stats.update(period=cadence.period,auto_cut=detect)
    assert stats['keys'][0]==0 and all(0<b-a<=cadence.period for a,b in zip(stats['keys'],stats['keys'][1:]+[len(frames)]))
    if not detect:assert stats['keys']==list(range(0,len(frames),30))""")
s=s.replace('if a.only_full:run=run[-len(SUITE):]','if a.only_full:run=run[-2*len(SUITE):]')
s=s.replace('if a.variants:run.extend(variants())','assert not a.variants').replace('16 if a.only_full else 86+16*a.full+128*a.variants','32 if a.only_full else 1+32*a.full')
assert "else 9" in s and 'boardF-full' not in s and '1+32*a.full' in s
(b/'cadence_capture.py').write_text(s.replace('paired-test.json','cadence-test.json'))
s=(b/'paired_test.py').read_text().replace('paired_capture','cadence_capture').replace('paired-test.json','cadence-test.json')
s=s.replace('data=dict(policy=', '''planned=list(app.trials(True))
assert len(planned)==33 and len(set(t.target for t in planned))==33
assert planned[0].live and all(t.height==480 and t.rate==30 for t in planned)
assert sum(t.n for t in planned[1:])==29700
for t in planned[1:]:
    assert t.reference is None and t.native.is_file()
    assert app.mod.frame_id(9<<48,854,480,30,key=False)>>48&255==9
data=dict(policy=''')
(b/'cadence_test.py').write_text(s)
(b/'cadence_session.sh').write_text((b/'paired_session.sh').read_text().replace('paired_capture.py','cadence_capture.py'))
