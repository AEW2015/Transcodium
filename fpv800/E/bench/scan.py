"""Extend task scoring over full hardware streams at multiple positions relative to each key."""
import os,sys,json,hashlib
from pathlib import Path
for name in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS'):os.environ[name]='1'
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from C.bench.videos import decoder
from score import SIZE,tasks,sha,E
from vision.score import summarize
from E.bench.measurements import OUT,table,jread,np
def scan(folder):
    m=jread(folder/'encode.json')
    n=m['timeline']
    assert not m['live'] and m['source_frames']==list(range(n)) and n>=600
    assert sha(folder/'stream.obu')==m['obu_sha256']
    trace=jread(folder/'scores.json')
    assert trace['selected']==list(range(n))
    steps=10
    total=10
    phases=[0,3,6,9,12,15,18,21,24,27]
    ticks=[((2*x+1)*(n//30)//(2*total))*30+phase for x,phase in enumerate(phases)]
    assert ticks[-1]+steps<n
    # The score clock is absolute. Every requested tick uses a preceding or current decoded sample.
    show=[trace['d50_source'][j:j+steps+1] for j in ticks]
    assert all(len(x)==11 and min(x)>=0 for x in show)
    results=[]
    raw=np.memmap(m['source'],np.uint8,'r',offset=m['start']*SIZE,shape=(n,SIZE))
    buf=np.empty((steps+1,SIZE),np.uint8)
    scratch=bytearray(SIZE)
    with decoder(folder,m['width'],m['height']) as proc:
        slot=0
        for j in range(n):
            assert proc.stdout.readinto(scratch)==SIZE
            if slot==total:continue
            for k,num in enumerate(show[slot]):
                if j==num:buf[k]=np.frombuffer(scratch,np.uint8)
            if j!=max(show[slot]):continue
            tick=ticks[slot]
            stats=tasks(raw,buf,frames=[0],ref_start=tick,steps=steps,psm=6 if m['scene']=='16' else 11)
            mode=m['arch']+('90' if folder.parent.parent.name.endswith('-refresh-full') else '')
            if mode in ('F90','H90'):mode=mode[0]+'9/90'
            if folder.parent.parent.name.endswith('-tuned-full'):mode+='9'
            if folder.parent.parent.name=='boardJ-retest-full':mode='J90 repeat'
            if folder.parent.parent.name=='boardE-retest-full':mode='E90 repeat'
            results.append(dict(arch=mode,height=m['height'],scene=m['scene'],video=m['name'],
                 tick=tick,phase=tick%30,source_sha256=hashlib.sha256(raw[tick:tick+11]).hexdigest(),**stats))
            slot+=1
        assert slot==total and not proc.stdout.read(1) and proc.wait()==0
    return results
def analyze(entry):
    token,target,p,expected,wait=entry
    if wait:
        import time
        for _ in range(wait):
            if (p.parent/'score.json').is_file():break
            time.sleep(1)
    values=scan(p.parent)
    target.write_text(json.dumps(dict(obu_sha256=expected,rows=values),indent=1))
    print(token,p.parent.name,flush=True)

def main():
    import argparse,concurrent.futures,multiprocessing
    parser=argparse.ArgumentParser()
    parser.add_argument('-j',type=int,default=1)
    parser.add_argument('--wait',type=int,default=0,help='Seconds to wait for a concurrent offline score per clip')
    parser.add_argument('tokens',nargs='*')
    args=parser.parse_args()
    pending=[]
    dest=OUT/'tasks'
    dest.mkdir(exist_ok=True)
    for token in dict.fromkeys(args.tokens):
        arch,height=token.split('-') if '-' in token else (token[0],token[1:])
        group=f'board{arch[0]}-refresh-full' if arch.endswith('90') else f'board{arch}-full'
        if arch in ('F9','H9'):group=f'board{arch[0]}-tuned-full'
        if arch=='J90r':group='boardJ-retest-full'
        if arch=='E90r':group='boardE-retest-full'
        trials=sorted((E/group/f'{arch[0]}-{height}p30').glob('*/encode.json'))
        assert len(trials)==16,token
        for p in trials:
            meta=jread(p)
            target=dest/(token+'-'+meta['scene']+'.json')
            if target.exists():
                assert jread(target)['obu_sha256']==meta['obu_sha256']
                continue
            pending.append((token,target,p,meta['obu_sha256'],args.wait))
    pending.sort(key=lambda row:row[2].parent.name)
    if args.j==1:
        for entry in pending:analyze(entry)
    elif pending:
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.j,mp_context=multiprocessing.get_context('spawn')) as pool:
            list(pool.map(analyze,pending))
    raw=[v for path in sorted(dest.glob('*.json')) for v in jread(path)['rows']]
    totals=[];phases=[];fingerprints={}
    for a,h in sorted(set((r['arch'],r['height']) for r in raw)):
        sample=[v for v in raw if (v['arch'],v['height'])==(a,h)]
        assert len(sample)==160 and len(set(x['scene'] for x in sample))==16
        for q in sample:
            key=(q['scene'],q['tick'])
            assert fingerprints.setdefault(key,q['source_sha256'])==q['source_sha256']
        totals.append(dict(arch=a,height=h,**summarize(sample)))
        for phase in range(0,30,3):
            phases.append(dict(arch=a,height=h,phase=phase,**summarize([r for r in sample if r['phase']==phase])))
    table('ten-window-runs',raw);table('ten-window-totals',totals);table('ten-window-phases',phases)
if __name__=='__main__':main()
