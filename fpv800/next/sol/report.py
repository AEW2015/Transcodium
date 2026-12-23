"""Verify all compact receipts, then report paired means and 30-frame trajectories."""
import csv, hashlib, json, statistics as st
from collections import defaultdict
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OUT=HERE/'results'
groups=('zero','nearest','new_axis','new_both','new_large')
def read(p):return json.loads(p.read_text())
def rows(p):return list(csv.DictReader(p.read_text().splitlines()))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def binhash(core):
    # Standalone verification also works after compiler products are retired.
    h,relative=(core.parents[1]/'binary.sha256').read_text().split()
    assert len(h)==64 and HERE/relative==core
    if core.exists():assert sha(core)==h
    return h
def dump(name,table):
    with (OUT/name).open('w') as f:
        w=csv.DictWriter(f,fieldnames=table[0]);w.writeheader();w.writerows(table)
def avg(r,k):return round(st.mean(float(x[k]) for x in r),6)
def summarize(m,all_rows,first,stop,scene):
    rr=[x for v in all_rows.values() for x in v[first:stop]]
    totals={c:sum(int(v[c]) for v in rr) for c in groups}
    count=sum(totals.values());explicit=count-totals['nearest']-totals['zero']
    bits={c:sum(float(v[c+'_bits']) for v in rr) for c in groups}
    sizes=[int(v['bytes']) for v in rr]
    windows=[sum(int(z['bytes']) for z in v[i:i+30]) for v in all_rows.values() for i in range(first,stop-29)]
    return dict(scene=scene,gain=m['gain'],cost=m['cost'],aq=m.get('aq'),start=first,stop=stop,
                vmaf=avg(rr,'vmaf'),neg=avg(rr,'neg'),ssim=avg(rr,'float_ssim'),kbps=round(st.mean(sizes)*.24,4),
                peak30=max(windows),rolling_excess=sum(z>100000 for z in windows),peak_frame=max(sizes),frame_excess=sum(z>3333 for z in sizes),
                mean_cycles=avg(rr,'cycles'),mean_cycle_delta=avg(rr,'cycle_delta'),model_late=sum(v['late'] for v in rr),
                peak_model_ms=round(max(v['model_ms'] for v in rr),4),max_queued=max(int(v['depth']) for v in rr),
                checked_blocks=count,ref_columns=sum(int(v['columns']) for v in rr),
                new=explicit,new_pct_moving=round(100*explicit/max(1,count-totals['zero']),4),**totals,
                mv_cdf_bytes=round(sum(bits.values())/8,2),
                **{c+'_bits_per_block':round(bits[c]/max(1,totals[c]),4) for c in groups})
def main():
    summary=[];trace=[];scenes=[]
    for trial in sorted(OUT.glob('*-90')):
        if not all((trial/s/'encode.json').exists() for s in ('01','02')):continue
        all_rows={}
        for scene in ('01','02'):
            d=trial/scene;m=read(d/'encode.json');rr=rows(d/'frames.csv')
            core=HERE/('build/joint/obj/Vcore' if m.get('aq') is not None else 'build/obj/Vcore')
            assert m['core']==binhash(core) and len(rr)==90 and m['csv']==sha(d/'frames.csv')
            orig=ROOT/'duel/sol/runs/final-90'/scene
            base=read(orig/'encode.json')
            assert all(base[k]==m[k] for k in ('conditioned_sha256','native_sha256','key_frames'))
            assert m['policy']==sha(ROOT/'duel/sol/policy.py') and m['detail']==sha(ROOT/'duel/sol/detail.so')
            assert m['last_bytes']==487424*90 and len(m['decoders'])==2
            old=rows(orig/'stream.csv')
            anchor=read(orig/'assessment.json')['ready_ms']
            elapsed=arrival=0
            for i,(x,y) in enumerate(zip(rr,old,strict=True)):
                assert x['frame']==str(i) and x['key']==y['key']
                n=int(x['searches'])
                assert n==sum(int(x[k]) for k in groups)==(1792 if int(x['key'])==0 else 0)
                assert int(x['columns'])==144*n
                diff=int(x['cycles'])-int(y['cycles'])
                # Illustrative service estimate from historical control (incl filter).
                # No claim to measure board time with a direct-core harness.
                launch=i*1000/30
                elapsed=max(elapsed,launch)+anchor[i]+diff*12e-6
                arrival=max(arrival,elapsed)+int(x['bytes'])*.01
                x.update(cycle_delta=diff,model_ms=arrival-launch,late=int(arrival>launch+50))
            if m.get('aq') in (8,9) and m['gain']==5 and m['cost']==0:
                astra=read(ROOT/'next/astra/results'/f"rt{m['aq']}-{scene}-90.json")
                assert all(astra[k]==m[k] for k in ('decoded_sha256','obu_sha256'))
            if m.get('aq')==0:
                prior=read(OUT/f"g{m['gain']}c{m['cost']}-90"/scene/'encode.json')
                assert all(prior[k]==m[k] for k in ('decoded_sha256','obu_sha256'))
            all_rows[scene]=rr
            scenes.append(summarize(m,{scene:rr},0,90,scene))
            for first in (0,30,60):
                trace.append(summarize(m,{scene:rr},first,first+30,scene))
        summary.append(summarize(m,all_rows,0,90,'flight'))
    summary.sort(key=lambda x:-x['vmaf'])
    dump('ranking.csv',summary);dump('scenes.csv',scenes);dump('trajectories.csv',trace)
    print('gain cost aq  VMAF     NEG     SSIM    kb/s     peak30   NEW    late(model)')
    for m in summary:
        print(*[m[k] for k in ('gain','cost','aq','vmaf','neg','ssim','kbps','peak30','new','model_late')])
if __name__=='__main__':main()
