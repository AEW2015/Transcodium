"""Summarize fresh-start simulations, grouped by matched pictures."""
import csv, json, math, sys
from statistics import fmean
from pathlib import Path

SCENES=('freestyle-peak','town','coast-fast','coast-slow','rockies-fast','rockies-slow')
MODES=('pilot','uv136','uv152','balanced','trim','detail','small_dc','half','restored','neutral')
def table(dest,rows):
    with dest.open('w',newline='') as f:
        w=csv.DictWriter(f,list(rows[0]),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)
def summarize(folder):
    records=[]
    for scene in SCENES:
        for mode in MODES:
            restored=mode=='restored'
            parent=folder/'runs'/scene/('half' if restored else mode)
            with (parent/('display.csv' if restored else 'frames.csv')).open() as f:
                frames=list(csv.DictReader(f))
            scores=json.loads((parent/('display.json' if restored else 'v1.json')).read_text())['frames']
            report=json.loads((parent/'info.json').read_text())
            if mode=='pilot':
                base=frames
                src=report['visible_sha256']
            if len(frames)!=len(base) or report['visible_sha256']!=src or len(frames)!=report['frames']:
                raise ValueError('Unpaired data')
            for i,(r,s) in enumerate(zip(frames,scores,strict=True)):
                if r['scene']!=scene or r['mode']!=mode or int(r['frame'])!=i or s['frameNum']!=i:
                    raise ValueError('Unexpected sequence')
                r['y_match']=int(r['y_sha256']==base[i]['y_sha256'])
                r['key_match']=int(r['key']==base[i]['key'])
                r['vmaf_v1']=s['metrics']['vmaf']
                records.append(r)
    table(folder/'frames.csv',records)
    rows=[]
    for scene in (*SCENES,'all'):
        for mode in MODES:
            data=[r for r in records if r['mode']==mode and (scene=='all' or scene==r['scene'])]
            n=len(data)
            def total(k): return sum(int(r[k]) for r in data)
            def avg(k): return fmean(float(r[k]) for r in data)
            def ms(k): return avg(k)/187500
            if mode=='pilot': norm=total('packet_bytes')
            row=dict(scene=scene,mode=mode,frames=n,mbps=avg('packet_bytes')*.00024,
                savings_pct=100*(1-total('packet_bytes')/norm),vmaf_v0=avg('vmaf'),vmaf_v1=avg('vmaf_v1'),
                uv_rmse=math.sqrt(total('uv_sse')/(n*2*960*540)),
                strong_uv_samples=total('strong_samples'),
                strong_uv_rmse=math.sqrt(total('strong_uv_sse')/(2*total('strong_samples'))) if total('strong_samples') else '',
                exact_y=total('y_match'),key_match=total('key_match'),keys=total('key'),
                paired_pilot_last_ms=ms('paired_last_cycles'),solo_last_ms=ms('solo_last_cycles'),
                solo_first_ms=ms('solo_first_cycles'),solo_last_planar_ms=ms('last_planar'),
                solo_stalls_ms=ms('solo_stalls'))
            rows.append({k:round(v,6) if isinstance(v,float) else v for k,v in row.items()})
    table(folder/'summary.csv',rows)
if __name__=='__main__':
    summarize(Path(sys.argv[1]))
