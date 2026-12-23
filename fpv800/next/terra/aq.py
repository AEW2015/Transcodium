"""Matched 90-frame H trials, report per scene and three 30-frame segments."""
from pathlib import Path
import argparse,json,hashlib,csv,statistics as st
ROOT=Path(__file__).resolve().parent/'results'
def read(path):
    with path.open() as f:return list(csv.DictReader(f))
def summarize(mode,scene):
    p=ROOT/f'{mode}-5-{scene}-90-g1-aq15'
    meta=json.loads((p/'results.json').read_text())
    trace=p/'stream.csv'
    assert hashlib.sha256(trace.read_bytes()).hexdigest()==meta['trace_sha256']
    rows=read(trace)
    assert len(rows)==90 and meta['pictures']==90 and meta['frames']==90
    assert meta['gain']==1 and meta['aq']==15 and meta['cost']==5
    assert meta['width']==854 and meta['height']==480
    assert meta['last_bytes']==43868160 and meta['windows']==61
    for j,r in enumerate(rows):
        assert int(r['frame'])==j
        assert int(r['frame_id'])==((1<<56)|(int(r['key'])<<61)|(1<<48)|(5<<44)|(15<<40)|(int(scene)<<24)|j)
        assert int(r['bytes'])<=3333
        assert int(r['prior'])==(0 if int(r['key']) else 15232)
        assert int(r['verified'])==int(r['written'])==15232
        if j>=29:
            assert sum(int(x['bytes']) for x in rows[j-29:j+1])==int(r['window_bytes'])<=100000
    return meta,rows
def report():
    data=[]
    for scene in ['01','02']:
        a,t=summarize('mix',scene);b,u=summarize('mixtwo',scene)
        for k in ['source_sha256','filtered_sha256']:assert a[k]==b[k]
        for k in ['key','frame_id','axi_bytes']:assert [r[k] for r in t]==[r[k] for r in u]
        for start,stop in [(0,90),(0,30),(30,60),(60,90)]:
            z=dict(scene=scene,start=start,stop=stop)
            for k in ['vmaf','neg','ssim','psnr_y','psnr_cb','psnr_cr','service_ms','delay_ms','bytes','moved']:
                for prefix,rows in [('base',t),('fine',u)]:
                    z[prefix+'_'+k]=st.mean(float(r[k]) for r in rows[start:stop])
                z['delta_'+k]=z['fine_'+k]-z['base_'+k]
            z['fine_new_vectors']=sum(int(r['strips']) for r in u[start:stop])
            for prefix,rows in [('base',t),('fine',u)]:
                z[prefix+'_peak_bytes']=max(int(r['bytes']) for r in rows[start:stop])
                z[prefix+'_late']=sum(float(r['delay_ms'])>50 for r in rows[start:stop])
                z[prefix+'_p95_ms']=st.quantiles([float(r['delay_ms']) for r in rows[start:stop]],n=100,method='inclusive')[94]
                z[prefix+'_max_rolling']=max(int(r['window_bytes']) for r in rows[start:stop] if r['window_bytes'])
            data.append(z)
            print(scene,start,stop,*(round(z['delta_'+k],5) for k in ['vmaf','neg','ssim','service_ms','bytes']))
    with (ROOT/'aq15.csv').open('w') as f:
        wr=csv.DictWriter(f,fieldnames=data[0]);wr.writeheader();wr.writerows(data)
if __name__=='__main__':report()
