"""Reconstruct each simulation manifest and check all comparisons without retained pictures."""
import os, csv, tempfile, sys, subprocess
from stage import *
import response
assert __debug__

def get(path):
    return json.loads((HERE/path).read_text())

def profile(tag):
    a=tag[0]
    pad=int(tag[1:].split('_')[0])
    g=layout(pad)
    d=HERE/tag
    with tempfile.TemporaryDirectory(prefix='sim.',dir=HERE) as tmp:
        subprocess.run([sys.executable,'-B',HERE/'prepare.py',tmp,tag],check=True)
        files=''.join(digest(p.read_bytes())+'  '+p.name+'\n' for p in sorted(Path(tmp).iterdir()))
        assert files==(d/'inputs.sha256').read_text()
    names={'OLD_SIZE','cold','guard_head','guard_tail','reset_inter'}
    if pad!=64:names.add('PREVIOUS_SIZE')
    if pad:names|={'first_pad','last_pad'}
    if a=='H':names|={'BAD_READBACK','BAD_PRIOR'}
    assert len(list(d.glob('*.json')))==len(names)+(1 if tag.endswith('_sol') else 2)
    for n in names:
        case=get(d/(n+'.json'))
        assert case['arch']==a and case['pad']==pad and case['case']==n and case['rejected']
        assert case['trace'][-1].endswith('status=82' if n.endswith('_SIZE') else 'status=81')
    records={}
    for name in (['edge'] if tag.endswith('_sol') else ['pair','edge']):
        r=get(d/(name+'.json'))
        assert r['arch']==a and r['pad']==pad and r['sol_mode']==6 and len(r['frames'])==2
        assert r['decode']['pictures']==2 and r['decode']['last_bytes']==974848
        assert r['cycles']==[int(l.split()[3]) for l in r['trace'] if l.startswith('PASS ')]
        assert all(0<f['bytes']<=3333 for f in r['frames'])
        if name=='pair':
            assert r['equal_prior']==(pad==64)
            if pad==64:
                old=get(ROOT/'again/astra'/(a+'_p6')/'pair.json')
                assert old['trace']==r['trace'] and old['decode']==r['decode']
        if name=='edge':
            old=ROOT/'again/records'/('focus'+a+'-g001c5q15e-full')/(a+'-480p30')/'01/stream.csv'
            with old.open() as f:
                first=list(csv.DictReader(f))[:2]
            assert [int(row['bytes'])==frame['bytes'] and row['last_check128']==frame['last_check128']
                for row,frame in zip(first,r['frames'])]==r['matched_board']
        records[name]=dict(cycles=r['cycles'],dma_ms=[x/250000 for x in r['cycles']],
            wire_bytes=[f['bytes'] for f in r['frames']],obu=r['decode']['obu_sha256'],
            in_stalls=[int(x.split(' in_stalls ')[1].split()[0]) for x in r['trace'] if x.startswith('PASS ')])
        if tag.endswith('_sol'):
            assert r['long_motion']=={'9':68,'10':28}
            records[name]['motion']=r['long_motion']
    return dict(h2c=g.h2c,words=g.words,requests=g.packets,negative=len(names),**records)

def check():
    tags=[a+t for a in INPUT for t in ('0','32','64','64_sol')]
    records={t:profile(t) for t in tags}
    for a in INPUT:
        patch=''.join(difflib.unified_diff(response.original(a).splitlines(True),
            response.revised(a).splitlines(True),fromfile=f'a/submit{a}.py',tofile=f'b/submit{a}.py'))
        assert patch==(HERE/f'submit{a}.py.patch').read_text()
        for prefix in ('edge','pair'):
            assert records[a+'0'][prefix]['obu']==records[a+'32'][prefix]['obu']!=records[a+'64'][prefix]['obu']
            assert records[a+'0'][prefix]['cycles']==records[a+'32'][prefix]['cycles']
        for pad in AFTER:
            assert {k:digest(v) for k,v in validate(INPUT[a],a,pad).items()}==AFTER[pad][a]
    for ext in ('0','32','64','64_sol'):
        for prefix in (['edge'] if ext.endswith('_sol') else ['pair','edge']):
            f=get('F'+ext+'/'+prefix+'.json')
            h=get('H'+ext+'/'+prefix+'.json')
            assert f['decode']==h['decode'] and f['frames']==h['frames']
    assert sum(r['negative'] for r in records.values())==64
    return records
if __name__=='__main__':
    records=check()
    out=HERE/'verified.json'
    if '--record' in sys.argv:out.write_text(json.dumps(records,indent=2)+'\n')
    else:assert get(out)==records
    print('PASS 8 manifests, 14 key/inter pairs, 64 fault cases and direct response patches')
