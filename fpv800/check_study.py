"""Validate the completed report, hardware receipts, independent checks and trace counts."""
from pathlib import Path
from collections import Counter
from html.parser import HTMLParser
from hashlib import sha256
import csv,json,subprocess,sys
import nbformat as nb
ROOT=Path(__file__).resolve().parent
D=ROOT/'reports'
E=ROOT/'evidence'
load=lambda p:json.loads(p.read_text())
get=lambda name:list(csv.DictReader((D/name).open()))
verify=dict(sim=170,alt=204,extended=64,key6=34,prefilter=34,q120=34,q240=17,board=374)
verify.update({'board-extended':64,'board-live':10})
result={}
for groups in (['sim','alt','extended','board','board-extended','board-live'],['q120','q240','key6'],['prefilter']):
    r=json.loads(subprocess.check_output([sys.executable,'-B',ROOT/'review/protocol.py',*groups]))
    assert not r['issues']
    for group,q in r['groups'].items():
        assert q['verified']==q['encodes']==verify[group]
        if group!='board-live':assert not q['over_1s_window']
        result[group]=q
(D/'checks.json').write_text(json.dumps(result,indent=2))
assert len(get('scenes.csv'))==sum(verify.values())
assert len(get('profiles.csv'))==59
assert len(get('camera.csv'))==61
assert Counter(x['group'] for x in get('scenes.csv'))==Counter(verify)
assert not any(int(x['decoder_drops']) for x in get('scenes.csv'))
assert len(get('implementation.csv'))==2
for a in 'AB':
    m=load(D/f'route-{a}.json')
    assert not m['issues'] and m['status']=='PASS_IN_SCOPE'
    assert m['route']['hashes']['routed.bit']==sha256((Path(m['route']['path'])/'routed.bit').read_bytes()).hexdigest()
    assert all(str(p['decoder_drops'])=='0' for p in get('camera.csv') if p['arch']==a)
    for p in sorted((E/'board-live').glob(a+'-*/cam')):
        m=load(p/'encode.json')
        t=m['capture']
        assert len(t['raw'])==m['timeline']==90
        slots=load(p/'camera-slots.json')
        assert len(slots)==90+t['incomplete_usb_slots']
        assert [s['frame_id'] for s in slots if 'frame_id' in s]==[s['frame_id'] for s in t['raw']]
        assert m['timeline']==len(m['source_frames'])+t['encode_skips']
        assert sha256((p/'live.i420').read_bytes()).hexdigest()==load(p/'score.json')['src_sha256']
a=load(ROOT/'A/experiments/board-parity.json')
b=load(ROOT/'review/board-last.json')
assert b['status']=='PASS' and not b['issues']
assert sum(v['passed'] for v in b['groups'].values())==224
for arch,n in [('A',a['matches']),('B',sum(v['pictures'] for v in b['groups'].values()))]:
    assert n==sum(int(q['decoded']) for q in get('scenes.csv') if q['arch']==arch and q['group'].startswith('board'))
    print(arch,n,'hardware pictures independently verified')
extra=load(ROOT/'review/confirm-last.json')
assert extra['status']=='PASS' and not extra['issues']
assert sum(g['pictures'] for g in extra['groups'].values())==3420
assert sum(g['passed'] for g in extra['groups'].values())==38
assert len(get('confirm-scenes.csv'))==32 and len(get('confirm-camera.csv'))==6
assert not load(D/'confirm-checks.json')['issues']
sessions=list(E.glob('session-*/rollback-receipt.json'))
assert len(sessions)==3
for file in sessions:
    r=load(file)
    assert r['sha256']=='0058ee7b9bfc811aa6d1dab2d18d9cd085d8281d392f8a3feaf1c09e1df202a9'
    assert r['load_verified'] and r['exit']==0 and not r['flash_programmed']
    t=load(file.with_name('trial-receipt.json'))
    assert t['load_verified'] and t['exit']==0 and not t['flash_programmed']
print('Isolated follow-up verified for 3,420 B pictures. Three rollback receipts verified.')
for name in ['FPV-800.executed.ipynb','input-monitor.ipynb']:
    doc=nb.read(D/name,as_version=4);nb.validate(doc)
    cells=[c for c in doc.cells if c.cell_type=='code']
    assert all(c.execution_count and all(o.output_type!='error' for o in c.outputs) for c in cells)
    print(name,len(cells),'executed')
class Links(HTMLParser):
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=='a' and (link:=attrs.get('href')) and not link.startswith(('#','https://','http://')):
            assert (D/link).is_file(),link
        if tag=='img':
            assert attrs['src'].startswith('data:image/')
for filename in ('study.html','frames.html','radar.html'): Links().feed((D/filename).read_text())
assert (D/'radar.html').read_text().count('<section id=')==4
print('PASS',sum(verify.values()),'scored streams, complete hardware and simulation cohorts')
