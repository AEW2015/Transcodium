"""Audit compact receipts and summarize exactly matched 30-frame runs."""
from pathlib import Path
from collections import defaultdict
from aggregate import ROOT,aggregate,load,save
from reference import totals
import statistics as st,json,hashlib
def summarize():
    aggregate();totals()
    groups=defaultdict(list)
    basis={}
    for p in sorted(ROOT.glob('*/results.json')):
        meta=json.loads(p.read_text())
        if meta['frames']!=30:continue
        table=p.parent/'stream.csv'
        assert hashlib.sha256(table.read_bytes()).hexdigest()==meta['trace_sha256']
        r=load(table)
        assert len(r)==meta['pictures']==30 and meta['last_bytes']==14622720
        assert meta['coded_width']==896 and meta['coded_height']==512
        assert meta['windows']==1 and meta['max_rolling_bytes']<=100000 and meta['peak_frame_bytes']<=3333
        assert not meta['failed_windows']+meta['over_cap']
        scene=meta['scene']
        fixed=meta['source_sha256'],meta['filtered_sha256'],[q['key'] for q in r]
        if meta['mode']=='base':basis[scene]=fixed
        assert fixed==basis[scene]
        for j,q in enumerate(r):
            assert int(q['frame'])==j and int(q['generation'])==j+1
            assert int(q['prior'])==int(1-int(q['key']))*15232
            assert int(q['written'])==int(q['verified'])==15232
            assert int(q['bytes'])<=3333
            assert int(q['write_bursts'])==int(q['verify_bursts'])==238
            assert int(q['prior_bursts'])==(0 if int(q['key']) else 1008)
        assert sum(int(q['bytes']) for q in r)==meta['max_rolling_bytes']
        key=(meta['mode'],meta.get('gain',5),meta['cost'],meta.get('aq',0),meta.get('cdef_preset',0))
        if int(scene)<=2:groups['flight',key].append((meta,r))
        if key[0]=='base':groups['suite',key].append((meta,r))
    summary=[]
    for (scope,(mode,g,c,a,pr)),pairs in groups.items():
        assert len(pairs)==(2 if scope=='flight' else 16)
        base=groups[scope,('mix',g,c,a,0)] if mode!='base' else pairs
        result=dict(group=scope,mode=mode,gain=g,cost=c,aq=a,preset=pr,filter_time_omitted=int(mode=='mixcdef'),
                    pictures=30*len(pairs),last_bytes=sum(m['last_bytes'] for m,_ in pairs))
        for k in ('d50_vmaf','d50_neg','d50_ssim','bps','service_p95','delay_p95','axi_MBps','psnr_y','psnr_cb','psnr_cr'):
            if k in pairs[0][0]:
                result[k]=st.mean(m[k] for m,_ in pairs)
                result['d_'+k]=result[k]-st.mean(m[k] for m,_ in base)
            else:result[k]=result['d_'+k]=None
        result.update(peak_bytes=max(m['peak_frame_bytes'] for m,_ in pairs),max_window=max(m['max_rolling_bytes'] for m,_ in pairs),
                      late=sum(m['late'] for m,_ in pairs),max_delay=max(float(r['delay_ms'])for _,t in pairs for r in t),
                      new_offsets=sum(int(r.get('fine',r.get('strips',r.get('far',0)))) for _,t in pairs for r in t))
        summary.append(result)
    save('summary.csv',summary)
if __name__=='__main__':summarize()
