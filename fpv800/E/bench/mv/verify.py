"""Cross-check mode-info field positions with archived RTL and a second decoder."""
from collections import Counter
from mi import (Decoder,EVIDENCE,HERE,LIB_SHA,ROOT,digest,filehash,json,library,load,
                np,require)
from reference import known_skips,known_vectors,FF,SKIP as FIXTURES
from extract import field,NEW,LAST,SKIP


def expected_new(ids):
    """Recompute F's reduced spatial stack on a complete raster.

    Only the above, left and top-right entries can be chosen. Duplicate
    candidates accumulate votes from up to six neighbors. np.argmax breaks
    ties in above, left, top-right order.
    """
    y,x=np.indices(ids.shape)
    up_right=(y>0)&(x+1<ids.shape[1])&~((x%2==1)&(y%2==1))&~((x%4==3)&(y%4>=2))
    valid=np.array([y>0,x>0,up_right,(x>0)&(y>0),y>=2,x>=2])
    places=[(-1,0),(0,-1),(-1,1),(-1,-1),(-2,0),(0,-2)]
    neighbors=np.array([np.roll(ids,(-dy,-dx),(0,1)) for dy,dx in places])
    weights=np.array([4,4,1,1,2,2])[:,None,None]
    votes=np.array([np.sum((candidate==neighbors)*valid*weights,axis=0)
                    for candidate in neighbors[:3]])*valid[:3]
    pred=neighbors[np.argmax(votes,axis=0),y,x]
    pred[0,0]=0
    return (ids!=0)&(ids!=pred)


def skip_fixture(lib,plain=False):
    totals=Counter()
    for scene,w,h,q,frames in known_skips(plain):
        with Decoder(lib,w,h) as dec:
            for i,(data,key,expected) in enumerate(frames):
                codes=field(dec.receive(data),key)
                require(not (codes&15).any(),'unexpected motion on zero-vector fixture')
                require(np.all((codes&LAST)==(0 if key else LAST)),'fixture reference mismatch')
                actual=(codes&SKIP)!=0
                require(np.array_equal(actual,expected),
                        f'fixture {scene} {w}x{h} Q{q} frame {i} plain={plain}: '
                        f'{np.count_nonzero(actual!=expected)} skip mismatches')
                totals.update(frames=1,blocks=codes.size,skipped=int(actual.sum()))
        totals.update(streams=1)
    return dict(totals)


def hardware(lib,folder):
    meta,units=load(folder)
    w,h=meta['width'],meta['height']
    totals=Counter()
    histogram=np.zeros(9,np.int64)
    previous_hash=meta['obu_sha256']
    with Decoder(lib,w,h) as dec:
        for i,((record,payload),(expected,unchanged)) in enumerate(zip(
                units,known_vectors(folder,meta,units),strict=True)):
            key=int(record['key'])
            codes=field(dec.receive(payload),key)
            require(np.all((codes&LAST)==(0 if key else LAST)),f'frame {i} unexpected reference')
            decoded=codes&15
            require(np.array_equal(decoded,expected),
                    f'frame {i} has {np.count_nonzero(decoded!=expected)} differences from SAD')
            require(np.array_equal((codes&NEW)!=0,expected_new(expected)),
                    f'frame {i} new vs nearest mismatch')
            skipped=(codes&SKIP)!=0
            require(not np.any(skipped & ~unchanged),f'frame {i} skip has nonzero residual')
            if not key:
                histogram+=np.bincount(decoded.ravel(),minlength=9)
            totals.update(frames=1,keys=key,blocks=codes.size,last=int((decoded.size if not key else 0)),
                          nonzero=int(np.count_nonzero(decoded)),newmv=int(np.count_nonzero(codes&NEW)),
                          skipped=int(skipped.sum()),
                          equal_prediction_without_skip=int(np.count_nonzero(unchanged&~skipped)))
    return dict(scene=str(folder.relative_to(EVIDENCE)),obu_sha256=previous_hash,
                native_sha256=meta['native_sha256'],vectors=histogram.tolist(),**totals)


def main():
    lib=library()
    proof=dict(lib_sha256=LIB_SHA,ffmpeg_sha256=filehash(FF),
               scripts={p:filehash(HERE/p) for p in ('mi.py','extract.py','reference.py','verify.py')},
               fixtures=filehash(FIXTURES/'results.json'))
    proof['skip']=skip_fixture(lib)
    proof['plain']=skip_fixture(lib,True)
    print('RTL skip fixtures',proof['skip'],'same levels, no skip',proof['plain'],flush=True)
    results=[]
    for arch,h in [('E',480),('F',480),('J',540),('E',360),('F',360),
                   ('F-mv9',480),('F-mv255',480)]:
        result=hardware(lib,EVIDENCE/f'board{arch}/{arch[0]}-{h}p30/01')
        results.append(result)
        print(result['scene'],result['frames'],'frames,',result['nonzero'],'nonzero,',
              result['skipped'],'skip',flush=True)
    require(all(np.sum([r['vectors'] for r in results],axis=0)>0),'unobserved vector')
    proof.update(status='PASS',captures=results)
    (HERE/'verification.json').write_text(json.dumps(proof,indent=2)+'\n')


if __name__=='__main__':main()
