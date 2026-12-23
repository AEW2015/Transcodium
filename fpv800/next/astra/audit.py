"""Verify frozen training receipts and source identities without opening footage."""
from pathlib import Path
from hashlib import sha256
from statistics import mean
import json,math
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
def load(p):return json.loads(p.read_text())
def digest(p):return sha256(p.read_bytes()).hexdigest()
assert digest(HERE/'overlay.py')=='d91a615e9ca14dc10ea5e191d70312ddfde805b717b5fceb9124a62532cbf051'
checked=[]
for directory in ['results','region']:
    for p in sorted((HERE/directory).glob('*.json')):
        m=load(p)
        scene,tag,n=m['scene'],m['trial'],m['n']
        assert scene.isdigit() and 1<=int(scene)<=16 and 1<=n<=90
        assert p.stem==f'{tag}-{scene}-{n}'
        code=('base' if tag=='base' else ('runtime' if tag.startswith('rt') else ('fixed9' if tag=='fixed9' else 'gate' if tag.startswith('gate') else 'sweep')))
        binary=ROOT/'duel/sol/build/obj/Vcore' if code=='base' else HERE/f'build/{code}/Vcore'
        if binary.exists():assert digest(binary)==m['core']
        if code!='base':assert (HERE/f'build/{code}/binary.sha256').read_text().split()[0]==m['core']
        reference=None
        if n==30:reference=ROOT/'evidence/boardF-mv9/F-480p30'/scene/'encode.json'
        if n==90:reference=ROOT/'duel/sol/runs/final-90'/scene/'encode.json'
        if reference:
            target=load(reference)
            assert target['native_sha256']==m['native_sha256'],p
            if n==90:assert target['conditioned_sha256']==m['conditioned_sha256']
        if n==90 and tag in ('rt0','rt9'):
            peer=ROOT/f'next/sol/results/a{tag[2:]}g5c0-90'/scene/'encode.json'
            if peer.is_file():
                peer=load(peer)
                assert all(m[k]==peer[k] for k in ('native_sha256','conditioned_sha256','obu_sha256','decoded_sha256','frame_record_hashes_sha256'))
        assert m['pictures']==len(m['rows'])==n
        sizes=[r[2] for r in m['rows']]
        assert [r[0] for r in m['rows']]==list(range(n))
        assert m['max_bytes']==max(sizes)
        assert m['oversize']==sum(z>3333 for z in sizes)
        windows=[sum(sizes[i:i+30]) for i in range(n-29)]
        assert m['window_peak']==max(windows,default=0)
        assert m['excess_windows']==sum(z>100000 for z in windows)
        assert math.isclose(m['kbps'],.24*sum(sizes)/n)
        for i,k in enumerate(('vmaf','neg','float_ssim'),start=5):
            assert math.isclose(m[k],mean(r[i] for r in m['rows']))
        if directory=='region':
            assert 0<=m['track_match']<=m['track_ref'] and n==30
            if tag in ('rt0','rt8'):
                equiv=HERE/'results'/f"{'bypass' if tag=='rt0' else 'center'}-{scene}-30.json"
                if equiv.is_file():assert load(equiv)['obu_sha256']==m['obu_sha256']
        if tag=='fixed9':
            full=load(HERE/'results'/f'rt9-{scene}-90.json')
            assert [x[:5] for x in full['rows'][:n]]==[x[:5] for x in m['rows']]
        checked.append(dict(path=str(p.relative_to(HERE)),n=n,digest=digest(p),over=m['oversize'],excess=m['excess_windows']))
media=[str(p) for p in HERE.rglob('*') if p.suffix in ('.obu','.yuv','.i420','.ivf','.mp4','.jpg','.png')]
assert not media,media
result=dict(overlay_sha256=digest(HERE/'overlay.py'),checks=len(checked),pictures=sum(r['n'] for r in checked),
            over_pictures=sum(r['over'] for r in checked),over_windows=sum(r['excess'] for r in checked),
            media=media,records=checked)
(HERE/'audit.json').write_text(json.dumps(result,indent=1)+'\n')
print('PASS', {k:v for k,v in result.items() if k!='records'})
