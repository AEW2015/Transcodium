"""Separate evaluation on a bounded training prefix. Never accesses test windows."""
from trial import (HERE,ROOT,BASE,RAW,FF,core,size,w,h,sha,data,hashlib,np,sys,json,csv,
                   subprocess,itertools,bisect,st)
from vision.score import score as tasks
from collections import Counter
from pathlib import Path
import argparse
import os
SIZE=1920*1080*3//2
Y=1920*1080


def score_stream(d,ref,shown,tag,n):
    # Just the coded prefix. Present stale pictures when packets miss 50 ms.
    dst=d/f'{tag}.json'
    if not dst.exists():
        pic=np.empty((n,SIZE),np.uint8)
        for i,k in enumerate(shown):
            if k>=0:pic[i]=ref[k]
            else:
                pic[i,:Y]=16
                pic[i,Y:]=128
        src=data(d.name)[1]
        cmd=[*BASE,*RAW,'pipe:0','-threads','1',*RAW,src,
             '-filter_complex_threads','1','-filter_complex',
             rf"[0:v][1:v]libvmaf=model='version=vmaf_v0.6.1\:name=vmaf|version=vmaf_v0.6.1neg\:name=neg':n_threads=1:log_fmt=json:log_path={dst.name}:shortest=1:repeatlast=0:feature=name=float_ssim",
             '-threads','1','-f','null','-']
        subprocess.run(cmd,input=memoryview(pic).cast('B'),cwd=d,check=True)
    rows=json.loads(dst.read_text())['frames']
    assert [q['frameNum'] for q in rows]==list(range(n))
    return {k:[q['metrics'][k] if j>=0 else 0 for q,j in zip(rows,shown,strict=True)] for k in ['vmaf','neg','float_ssim']}


def evaluate(d,do_tasks):
    with (d/'stream.csv').open() as f:rows=list(csv.DictReader(f))
    report=json.loads((d/'encode.json').read_text())
    n=len(rows)
    assert 10<n<=90 and n==report['pictures']
    assert report['core']==sha(core) and report['trace_sha256']==sha(d/'stream.csv') and report['obu_sha256']==sha(d/'stream.obu')
    native,src=data(d.name)
    with native.open('rb') as f:assert hashlib.sha256(f.read(n*size)).hexdigest()==report['native_sha256']
    sizes=[int(v['bytes']) for v in rows]
    assert sum(sizes)==(d/'stream.obu').stat().st_size
    # Host simulation cannot measure PCIe. Use the physical F9/90 pacing
    # observed on the same picture plus measured policy time. Host jitter
    # here is a model input, not a new measurement of the board.
    ctrl=ROOT/'evidence/boardF-refresh-full/F-480p30'/d.name
    with (ctrl/'stream.csv').open() as f:previous=list(itertools.islice(csv.DictReader(f),n))
    assert len(previous)==n
    assert [int(r['key']) for r in rows]==[int(r['key']) for r in previous]
    pre=np.array([int(r['preprocess_ns']) for r in rows])*1e-6
    ready=[float(p['ready_ms'])+(0 if report['variant']=='base' else float(x)) for p,x in zip(previous,pre)]
    ticks=[i*1000/30 for i in range(n)]
    stop=arrival=0.
    arrivals=[]
    for t,service,z in zip(ticks,ready,sizes):
        stop=max(stop,t)+service
        arrival=max(arrival,stop)+z*.01
        arrivals.append(arrival)
    delay=[a-t for a,t in zip(arrivals,ticks)]
    shown=[min(i,bisect.bisect_right(arrivals,t+50)-1) for i,t in enumerate(ticks)]
    # Recreate the reference display transform from the project scorer.
    stream=[*BASE,'-c:v','libdav1d','-f','obu','-i',d/'stream.obu','-vf',
            f'crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1','-fps_mode','passthrough',
            '-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
    rec=np.frombuffer(subprocess.check_output(stream),np.uint8).reshape(n,SIZE)
    clean=score_stream(d,rec,list(range(n)),'held',n)
    late=score_stream(d,rec,shown,'d50',n) if shown!=list(range(n)) else clean
    old=[q['metrics']['vmaf'] for q in json.loads((d/'vmaf.json').read_text())['frames']]
    delta=float(np.max(np.abs(np.subtract(old,clean['vmaf']))))
    assert delta<1e-5,('scorers disagree',d,delta)
    ref=np.memmap(src,dtype=np.uint8,mode='r',shape=(n,SIZE))
    color_error=[]
    for i,j in enumerate(shown):
        uv=rec[j,Y:] if j>=0 else 128
        color_error.append(float(np.abs(ref[i,Y:].astype(np.int16)-uv).mean()))
    task={}
    if do_tasks:
        mid=n//2
        window=shown[mid:mid+11]
        out=rec[window]
        for i,j in enumerate(window):
            if j<0:out[i,:Y]=16;out[i,Y:]=128
        task=tasks(ref,out,frames=[0],ref_start=mid,steps=len(out)-1,psm=6 if d.name=='16' else 11)
    rolling=[sum(sizes[i:i+30]) for i in range(n-29)]
    stats=dict(scene=d.name,variant=report['variant'],n=n,keys=len(report['key_frames']),
               kbps=.24*sum(sizes)/n,max_bytes=max(sizes),over_picture=sum(z*30>100000 for z in sizes),
               rolling_windows=len(rolling),max_rolling=max(rolling,default=0),
               excess_windows=sum(z>100000 for z in rolling),
               pre_p50_ms=float(np.percentile(pre,50)),pre_p95_ms=float(np.percentile(pre,95)),
               arrival_p95_ms=float(np.percentile(delay,95)),late=sum(x>50 for x in delay),
               holds=sum(j==k and j>=0 for j,k in zip(shown,shown[1:])),blank=shown.count(-1),
               vmaf=st.mean(clean['vmaf']),ssim=st.mean(clean['float_ssim']),
               neg=st.mean(clean['neg']),d50_neg=st.mean(late['neg']),d50_vmaf=st.mean(late['vmaf']),d50_ssim=st.mean(late['float_ssim']),
               d50_uv_mae=st.mean(color_error),**task)
    detail=dict(stats=stats,model='Observed matched original F9/90 PCIe service + measured host filter, then 800 kb/s serial OBU FIFO',
                control_trace=str(ctrl/'stream.csv'),ready_ms=ready,arrival_ms=arrivals,
                d50_shown=shown,bytes=sizes,rolling_bytes=rolling,uv_mae=color_error,held=clean,d50=late)
    (d/'assessment.json').write_text(json.dumps(detail,indent=2))
    return stats


def summarize(records,title):
    fields=('n','over_picture','rolling_windows','excess_windows','late','holds','blank','track_ref','track_match','object_ref','object_match','word_ref','word_match')
    total={key:sum(r[key] for r in records) for key in fields if key in records[0]}
    for key in ('vmaf','neg','ssim','d50_neg','d50_vmaf','d50_ssim','d50_uv_mae','pre_p50_ms','pre_p95_ms','kbps','arrival_p95_ms'):
        total[key]=round(st.mean(x[key] for x in records),6)
    for key in ('max_bytes','max_rolling'):
        total[key]=max(r[key] for r in records)
    return dict(subset=title,variant=records[0]['variant'],**total)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('n',type=int)
    p.add_argument('clips')
    p.add_argument('variants',nargs='+')
    p.add_argument('--tasks',action='store_true')
    p.add_argument('--name',required=True)
    args=p.parse_args()
    scenes=args.clips.split(',')
    reports=[]
    for scene in scenes:
        for variant in args.variants:
            result=evaluate(HERE/'runs'/f'{variant}-{args.n:02}'/scene,args.tasks)
            reports.append(result)
            print(variant,scene,*[round(result[k],4) for k in ('d50_vmaf','d50_neg','d50_ssim','d50_uv_mae','pre_p50_ms')],flush=True)
    totals=[summarize(selected,title) for v in args.variants for title,ids in [('flight',('01','02')),('all',scenes)]
            if (selected:=[r for r in reports if r['scene'] in ids and r['variant']==v])]
    for path,records in ((args.name+'-scenes.csv',reports),(args.name+'-summary.csv',totals)):
        with (HERE/path).open('w') as f:
            writer=csv.DictWriter(f,fieldnames=records[0])
            writer.writeheader()
            writer.writerows(records)
    print(json.dumps(totals))
