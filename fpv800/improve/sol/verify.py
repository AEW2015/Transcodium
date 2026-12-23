"""Retest immutable input hashes, geometry and independent simulation controls."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
from prepare import HERE,ROOT,copy
import stage,fine

def sha(path):return sha256(path.read_bytes()).hexdigest()
def load(path):return json.loads(path.read_text())
def stamps(tag):
    return {k:v for v,k in (s.split() for s in (HERE/f'build/{tag}/sources.sha256').read_text().splitlines())}
def main():
    out={}
    for n,insert,wanted,label in ((11,stage.stage,stage.HASH,'stretch'),(15,fine.stage,fine.BASE,'finer')):
        for arch in ('F','H'):
            tag=f'{arch}{n}'
            with TemporaryDirectory(dir=HERE/'build') as d:
                p=Path(d)
                copy(arch,list(wanted),p)
                hashes=insert(d)
                assert hashes.keys()==wanted.keys()
                s=stamps(tag)
                assert all(h==s[f]==sha(p/f) for f,h in hashes.items())
                cad=ROOT/f'improve/cad/{arch}/{label}/rtl'
                assert all(h==sha(cad/f) for f,h in hashes.items())
                assert 'PASS seed=' in (HERE/f'results/oracle{n}.log').read_text()
                out[tag]=hashes
        assert out[f'F{n}']==out[f'H{n}']
    root=HERE/'results'
    a,b=load(root/'stress.json'),load(root/'H11-stress.json')
    for k in ('obu_sha256','decoded_sha256','frame_record_hashes_sha256','last_bytes'):assert a[k]==b[k]
    assert a['offset4']==sum(a[k] for k in ['minus48','plus48','minus64','plus64'])
    for suffix in ['01','02','stress']:
        for n in [11,15]:
            m=load(root/f'H{n}-{suffix}.json')
            assert len(m['records'])==m['pictures']
            assert m['last_bytes']==487424*m['pictures']
            if n==15:assert 'frame 0 LAST check mismatch' in m['columns_rejected']
            for r in m['records'].values():
                assert r['prior'] in (0,15232) and r['written']==r['verified']==15232
                assert r['columns']==(0 if not r['prior'] else 1792*16*n)
    (root/'rtl.json').write_text(json.dumps(out,indent=2)+'\n')
    print('PASS F and H candidate source identity, matching stress sequence and dual decoder checks')
if __name__=='__main__':main()
