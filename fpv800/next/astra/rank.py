"""Summarize independent 30-frame probes and detect spatial redistribution."""
from pathlib import Path
import json,csv,statistics
root=Path(__file__).resolve().parent
D=root/'region'
def read(path):return json.loads(path.read_text())
def report(variant,index):
    clips=[f'{i:02}' for i in index]
    pairs=[]
    for scene in clips:
        x=D/f'{variant}-{scene}-30.json'
        b=D/f'rt0-{scene}-30.json'
        if not x.exists() or not b.exists():return
        x,b=read(x),read(b)
        assert all(b[k]==x[k] for k in ('scene','native_sha256','conditioned_sha256','track_ref','tick','core','n'))
        assert x['n']==30 and x['tick']==15
        assert [r[:2] for r in x['rows']]==[r[:2] for r in b['rows']]
        pairs.append((x,b))
    item=dict(mode=variant,clips=len(clips),frames=len(clips)*30)
    for key in ('vmaf','neg','float_ssim','p_center','p_border','p_y','p_uv','kbps'):
        item[key]=round(statistics.mean(x[key] for x,b in pairs),5)
        item['d_'+key]=round(statistics.mean(x[key]-b[key] for x,b in pairs),5)
    for k in ('vmaf','neg','float_ssim'):
        item[k+'_wins']=sum(x[k]>b[k] for x,b in pairs)
    for k in ('max_bytes','window_peak'):item[k]=max(x[k] for x,b in pairs)
    for k in ('oversize','excess_windows','track_ref','track_match'):item[k]=sum(x[k] for x,b in pairs)
    return item

if __name__=='__main__':
    names=sorted({p.name.split('-')[0] for p in D.glob('rt*-*-30.json')})
    for label,idx in [('flight',range(1,3)),('others',range(3,17)),('all16',range(1,17))]:
        results=[r for q in names if (r:=report(q,idx)) is not None]
        results.sort(key=lambda r:-r['vmaf'])
        if not results:continue
        print(label)
        with (D/(label+'.csv')).open('w') as f:
            w=csv.DictWriter(f,fieldnames=results[0]);w.writeheader();w.writerows(results)
        for r in results:
            print(*(r[k] for k in ('mode','d_vmaf','d_neg','d_float_ssim','d_p_center','d_p_border','d_p_uv','track_match','track_ref','max_bytes','window_peak')))
