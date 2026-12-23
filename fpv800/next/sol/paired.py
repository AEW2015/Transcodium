"""Two matched simulations per scene. Per-block choices are transient in memory."""
import argparse,csv,hashlib,json,sys
from concurrent.futures import ThreadPoolExecutor
from measure import HERE, ROOT, trial, sha
from report import summarize,read,rows,binhash
DIR=HERE/'results/paired'
EXTRA=['reordered','changed','changed_g5','to_zero','to_nearest','to_new','from_new']
PAIR=['choice_changed','both_explicit','new_to_zero','new_to_nearest','other_to_new']
def dump(path,table):
    with path.open('w') as dst:
        w=csv.DictWriter(dst,fieldnames=table[0]);w.writeheader();w.writerows(table)
def label(mode,n):
    g,c,a=mode
    return f'a{a}g{g}c{c}-{n:02}'
def compare(entry,selection,scene,n):
    (base,old,rr),(new,out,cc)=entry
    assert all(base[k]==new[k] for k in ('conditioned_sha256','native_sha256','key_frames','pictures','core'))
    raw=[]
    for i,(left,right) in enumerate(zip(old,out,strict=True)):
        assert len(left)==len(right)
        diff=explicit=zero=nearest=other=0
        for a,b in zip(left,right,strict=True):
            x=a&15;xp=a>>4;y=b&15;yp=b>>4
            diff+=x!=y
            xnew=x!=0 and x!=xp
            ynew=y!=0 and y!=yp
            explicit+=xnew and ynew
            zero+=xnew and y==0
            nearest+=xnew and y!=0 and y==yp
            other+=ynew and not xnew
        assert explicit+zero+nearest==sum(rr[i][k] for k in ('new_axis','new_both','new_large'))
        assert explicit+other==sum(cc[i][k] for k in ('new_axis','new_both','new_large'))
        raw.append(dict(frame=i,choice_changed=diff,both_explicit=explicit,new_to_zero=zero,new_to_nearest=nearest,other_to_new=other))
    d=DIR/label(selection,n)/scene
    dump(d/'pair.csv',raw)
    report=dict(scene=scene,n=n,baseline=label((5,0,0),n),candidate=label(selection,n),
                control_hash=base['choices_sha256'],candidate_hash=new['choices_sha256'],
                pair_csv=sha(d/'pair.csv'),**{k:sum(x[k] for x in raw) for k in PAIR})
    (d/'pair.json').write_text(json.dumps(report,indent=2))
def summarize_arm(meta,allrows,scope,n):
    d=summarize(meta,allrows,0,n,scope)
    d.update({k:sum(int(z[k]) for scene in allrows.values() for z in scene) for k in EXTRA})
    d['windows']=len(allrows)*(n-29)
    d['frames']=len(allrows)*n
    d['duration_kcycles']=sum(int(z['cycles']) for scene in allrows.values() for z in scene)/1000
    return d
def load(d):
    meta=read(d/'encode.json')
    assert meta['csv']==sha(d/'frames.csv') and meta['core']==binhash(HERE/'build/paired/obj/Vcore')
    assert len(meta['decoders'])==2
    rr=rows(d/'frames.csv')
    anchor=ROOT/'duel/sol/runs/final-90'/meta['scene']
    old=rows(anchor/'stream.csv')
    ready=read(anchor/'assessment.json')['ready_ms']
    elapsed=arrival=0
    for i,x in enumerate(rr):
        assert int(x['frame'])==i and x['key']==old[i]['key']
        count=int(x['searches'])
        assert count==(0 if int(x['key']) else 1792) and int(x['columns'])==144*count
        delta=int(x['cycles'])-int(old[i]['cycles'])
        launch=i*1000/30
        elapsed=max(elapsed,launch)+ready[i]+delta*12e-6
        arrival=max(arrival,elapsed)+int(x['bytes'])*.01
        x.update(cycle_delta=delta,model_ms=arrival-launch,late=int(arrival>launch+50))
    return meta,rr
def report(selection,scenes,n):
    candidate=DIR/label(selection,n);base=DIR/label((5,0,0),n)
    records=[];comparison=[];allbase={};allnew={}
    for scene in scenes:
        t=candidate/scene
        pair=read(t/'pair.json')
        assert pair['pair_csv']==sha(t/'pair.csv')
        bm,br=load(base/scene);cm,cr=load(t)
        assert bm['choices_sha256']==pair['control_hash'] and cm['choices_sha256']==pair['candidate_hash']
        assert bm['native_sha256']==cm['native_sha256'] and bm['conditioned_sha256']==cm['conditioned_sha256']
        allbase[scene]=br;allnew[scene]=cr
        b=summarize_arm(bm,{scene:br},scene,n);c=summarize_arm(cm,{scene:cr},scene,n)
        records.extend((b,c));comparison.append(dict(scene=scene,**{k:pair[k] for k in PAIR},
            **{k:round(c[k]-b[k],6) for k in ('vmaf','neg','ssim','kbps','mean_cycles','model_late','mv_cdf_bytes')}))
    summary=[]
    for scope,ids in [('flight',[s for s in scenes if s in ('01','02')]),('all',scenes)]:
        if not ids:continue
        summary.extend(summarize_arm(m,{s:a[s] for s in ids},scope,n) for m,a in ((bm,allbase),(cm,allnew)))
    dump(candidate/'comparison.csv',comparison);dump(candidate/'scenes.csv',records);dump(candidate/'summary.csv',summary)
    print('verified scenes',len(scenes),'changed choices',sum(r['choice_changed'] for r in comparison),flush=True)
    for m in summary:print(*[m[k] for k in ('scene','gain','cost','aq','vmaf','neg','ssim','kbps','peak30','new_pct_moving','checked_blocks','changed','model_late')],flush=True)
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('mode',help='gain:cost:allocation')
    ap.add_argument('--frames',type=int,choices=(30,90),default=90)
    ap.add_argument('--clips',default=','.join(f'{s:02}' for s in range(1,17)))
    ap.add_argument('--report',action='store_true')
    args=ap.parse_args()
    n=args.frames;selection=tuple(map(int,args.mode.split(':')))
    scenes=args.clips.split(',')
    assert len(set(scenes))==len(scenes) and all(s in [f'{i:02}' for i in range(1,17)] for s in scenes)
    assert len(selection)==3 and selection!=(5,0,0)
    if not args.report:
        with ThreadPoolExecutor(max_workers=2) as p:
            for scene in scenes:
                if (DIR/label(selection,n)/scene/'pair.json').exists():continue
                pairs=[p.submit(trial,(scene,*mode,n),True) for mode in [(5,0,0),selection]]
                compare([f.result() for f in pairs],selection,scene,n)
    report(selection,scenes,n)
if __name__=='__main__':main()
