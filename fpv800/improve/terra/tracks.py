"""Independent raw/deblock/boost tracking options. No pilot branch changes.
Use twenty-four non-overlapping 11-tick windows per 270-tick prefix.
"""
from sweep import *
def test(d,out):
    meta=json.loads((d/'encode.json').read_text())
    assert not meta['live'] and meta['timeline']==270 and meta['source_frames']==list(range(270))
    assert meta['obu_sha256']==sha(d/'stream.obu') and meta['trace_sha256']==sha(d/'stream.csv')
    params={k:CANDIDATES[k] for k in ('copy','deblock','four','current','twelve')}
    params.update({'denoise':(2,44,14,1,0,1,-6,10),'denoise_no_deblock':(0,0,0,0,0,1,-6,10)})
    filters={k:Filter(params=v) for k,v in params.items()}
    samples={k:[] for k in filters}
    with decoder(d/'stream.obu') as dec,open(meta['source'],'rb')as src:
        for j in range(24):
            tick=11*j
            frames=[dec.stdout.read(SIZE)for k in range(11)]
            assert all(len(x)==SIZE for x in frames)
            ref=src.read(REF*11)
            assert len(ref)==11*REF
            for k,f in filters.items():
                inp=b''.join(bytes(f.apply(x))for x in frames)
                if k=='copy':assert inp==b''.join(frames)
                got=subprocess.check_output(UP,input=inp)
                q=score(ref,got,frames=[0],steps=10,objects=False,ocr=False)
                samples[k].append(dict(tick=tick,**q))
        assert len(dec.stdout.read())==6*SIZE and dec.wait()==0
    table=[dict(arch=meta['arch'],scene=meta['scene'],method=k,**summarize(v))for k,v in samples.items()]
    for q in table:print(d.name,q['method'],q['track_match'],q['track_ref'],q['track_found'],flush=True)
    out.mkdir(exist_ok=True)
    with (out/(meta['arch']+meta['scene']+'.json')).open('x')as f:
        json.dump(dict(params=params,results=table,windows=samples,obu_hash=meta['obu_sha256'],entry=meta['entry'],
                 files={str(x.relative_to(ROOT)):sha(x)for x in (BASE/'post.so',HERE/'sweep.py',Path(__file__),ROOT/'vision/score.py')}),f,indent=1)
if __name__=='__main__':
    assert __debug__
    for d in sys.argv[1:]:test(Path(d),Path('tracking'))
