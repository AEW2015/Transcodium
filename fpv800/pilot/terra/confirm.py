"""Compare actual host scalar filter, trigger and key decisions against H simulation records."""
import csv,hashlib,json,sys
from validate_filter import native,sha,ROOT,HERE
from report import load,data
sys.path.insert(0,str(ROOT/'pilot/bench'))
from policy import Gain
from H.bench.key_policy import KeyPolicy
R=HERE/'results'
def replay(scene,n,kinds):
    sim=load(R/'identity.json')
    clips={k:data(R/f'H11-{k}-{scene}-{n}',sim) for k in kinds}
    host={k:Gain('g001c5q15k90'+('a' if k=='e' else k)) for k in kinds}
    h={k:hashlib.sha256()for k in kinds}
    differing={k:[]for k in kinds}
    cadence=KeyPolicy(period=90,auto_cut=True)
    source=hashlib.sha256()
    for i,raw in enumerate(native(scene,n)):
        key=cadence.select((854,480),raw)
        source.update(raw)
        for k,fn in host.items():
            row=clips[k][1][i]
            assert int(row['key'])==key
            selected=fn.select(key)
            assert selected>>4==5
            if (selected&15)!=int(row['aq']):differing[k].append(i)
            fed,gain=fn.apply(raw)
            assert gain==1 and raw[854*480:]==fed[854*480:]
            h[k].update(fed)
            fn.accept(int(row['bytes']))
        cadence.accept((854,480),key)
    for k,(m,rows)in clips.items():
        assert m['conditioned']==h[k].hexdigest()
        assert m['source']==source.hexdigest()
        traffic=0
        for j,row in enumerate(rows):
            assert int(row['step'])==7163 and int(row['budget'])==3186
            assert int(row['columns'])==315392*(1-int(row['key']))
            assert int(row['bank'])==(j+1)%2 and int(row['generation'])==j+1
            assert int(row['written'])==int(row['verified'])==15232
            assert int(row['prior'])==15232*(1-int(row['key']))
            assert int(row['axi_bytes'])==487424*(3-int(row['key']))
            traffic+=int(row['axi_bytes'])
        yield dict(scene=scene,prefix=n,preset=k,records=n*1792,readback_bytes=n*487424,
              axi_bytes=traffic,filtered_sha256=h[k].hexdigest(),native_sha256=source.hexdigest(),
              aq_mismatch_if_replaying_bytes=differing[k])
if __name__=='__main__':
    assert __debug__
    studies=[]
    for n in (30,60):
        kinds=[k for k in 'ejbd' if all((R/f'H11-{k}-{scene}-{n}/encode.json').is_file() for scene in ('01','02'))]
        assert kinds[:2]==['e','j']
        for scene in ('01','02'):
            studies.extend(replay(scene,n,kinds))
    paths=['pilot/bench/policy.py','pilot/bench/filter.so','pilot/terra/oracle.so','H/bench/key_policy.py',
           'pilot/sol/track.py','vision/score.py','again/terra/post.so','improve/terra/settings.py','pilot/terra/confirm.py',
           'pilot/terra/simulate.py','pilot/terra/report.py','pilot/terra/validate_filter.py']
    manifest={p:sha(ROOT/p)for p in paths}
    (R/'confirmed.json').write_text(json.dumps(dict(manifest=manifest,probes=studies),indent=1)+'\n')
    print([(x['scene'],x['prefix'],x['preset'],x['aq_mismatch_if_replaying_bytes']) for x in studies])
