from tempfile import TemporaryDirectory
from pathlib import Path
from statistics import mean
from bisect import bisect_right
import hashlib,csv,json,sys,subprocess,time,os,multiprocessing as mp
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from score import BASE,SIZE,tasks,metrics,score_dir,timing
from sweep import sha, E
from totals import jread
from B.camera_prep import conversion_function
import numpy as np

LIVE=[f'boardC-live{i}' for i in range(1,7)]
RETEST=[f'confirmC-ram{j}' for j in [1,2,3]]
GROUPS=['boardC','boardC-extended',*LIVE,'boardC-endurance']

def measure_large(tmp,src,dec,pics,ix):
    """Use source and decoder files directly whenever no holding is needed."""
    if len(pics)!=len(ix) or any(i!=j for i,j in enumerate(ix)):
        dec=tmp/'held.yuv'
        blank=bytes([16])*2073600+bytes([128])*1036800
        with dec.open('wb') as f:
            for j in ix:f.write(pics[j] if j>=0 else blank)
    args=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
    subprocess.run([*BASE,*args,dec,'-threads','1',*args,src,'-filter_complex_threads','1',
            '-filter_complex','[0:v][1:v]libvmaf=model=version=vmaf_v0.6.1:n_threads=1:log_fmt=json:log_path=m.json:shortest=1:repeatlast=0:feature=name=float_ssim',
            '-threads','1','-f','null','-'],check=True,cwd=tmp)
    rows=jread(tmp/'m.json')['frames']
    assert [x['frameNum'] for x in rows]==list(range(len(ix)))
    return [[x['metrics'][k] if j>=0 else 0. for j,x in zip(ix,rows)] for k in ['vmaf','float_ssim']]

def read_disk(tmp,d,w,h,n):
    digests=[]
    for lib in ('libdav1d','libaom-av1'):
        dst=tmp/lib
        cmd=[*BASE,'-c:v',lib,'-f','obu','-i',d/'stream.obu','-vf',
             f'crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1','-fps_mode','passthrough',
             '-threads','1','-pix_fmt','yuv420p','-f','rawvideo',dst]
        subprocess.run(cmd,check=True)
        assert dst.stat().st_size==n*SIZE
        digests.append(sha(dst))
    assert digests[0]==digests[1]
    subprocess.run(['cmp',tmp/'libdav1d',tmp/'libaom-av1'],check=True)
    (tmp/'libaom-av1').unlink()
    pics=np.memmap(tmp/'libdav1d',np.uint8,'r',shape=(n,SIZE))
    return pics,digests

def long_run(d,read_pixels=None,measure=measure_large):
    """No frame subsampling or metric restarts. Use memmap for 1080p arrays."""
    if (d/'score.json').exists():return str(d)+' cached'
    m=jread(d/'encode.json')
    live=m['live']
    assert m['fps']==30 and m['start']==0
    frames=m['timeline']
    selected=m['source_frames']
    n=len(selected)
    with (d/'stream.csv').open() as f:rows=list(csv.DictReader(f))
    assert sha(d/'stream.csv')==m['trace_sha256'] and sha(d/'stream.obu')==m['obu_sha256']
    yuv=Path(m['source'])
    assert yuv.stat().st_size==frames*SIZE
    ref=np.memmap(yuv,np.uint8,'r',shape=(frames,SIZE))
    service=[float(x['ready_ms']) for x in rows]
    stamps=[int(x['done_ns']) for x in rows]
    sizes=[int(x['bytes']) for x in rows]
    assert len(sizes)==n and sum(sizes)==(d/'stream.obu').stat().st_size
    if live:
        raw=m['capture']['raw']
        zero=raw[0]['dequeue_ns']
        orig=[(x['dequeue_ns']-zero)/1e6 for x in raw]
        comp=[(x-zero)/1e6 for x in stamps]
        win=[sum(sizes[bisect_right(stamps,t-10**9):j+1]) for j,t in enumerate(stamps)]
        arr=[]; prev=0
        for ready,z,row in zip(comp,sizes,rows,strict=True):
            head=int(row['head_bytes'])
            if head:prev=max(prev,(int(row['first_ns'])-zero)/1e6)+head/98
            prev=max(prev,ready)+(z-head)/98
            arr.append(prev)
        wall=m['wall_s']
    else:
        assert n==frames and selected==list(range(frames))
        orig=[k*1000/30 for k in selected]
        win=[sum(sizes[k:k+30]) for k in range(n-29)]
        comp,arr=timing(selected,sizes,service)
        wall=n/30
    delay=[a-orig[t] for a,t in zip(arr,selected)]
    held=[bisect_right(selected,k)-1 for k in range(frames)]
    trace=dict(selected=selected,bytes=sizes,service_ms=service,packet_ms=comp,arrival_ms=arr,delay_ms=delay)
    cols={}
    w,h=m['width'],m['height']
    with TemporaryDirectory(dir=ROOT/'work') as tmp:
        tmp=Path(tmp)
        pics,digests=(read_pixels or read_disk)(tmp,d,w,h,n)
        for budget in [0,50,1000/30,2000/30]:
            tag='held' if not budget else 'd'+str(round(budget))
            ix=held if not budget else [min(held[k],bisect_right(arr,t+budget)-1) for k,t in enumerate(orig)]
            shown=[selected[j] if j>=0 else -1 for j in ix]
            trace[tag+'_source']=shown
            if budget:
                cols.update({tag+'_late':sum(x>budget for x in delay),tag+'_blank':shown.count(-1),
                    tag+'_unused':n-len(set(shown)-{-1}),tag+'_fresh':sum(i==j for i,j in enumerate(shown)),
                    tag+'_repeats':sum(i==j>=0 for i,j in zip(shown,shown[1:]))})
            if budget not in (0,50):continue
            if budget and ix==held:
                pair=[trace['held_'+k] for k in ('vmaf','ssim')]
            else:pair=measure(tmp,yuv,tmp/'libdav1d',pics,ix)
            for key,values in zip(('vmaf','ssim'),pair):
                trace[tag+'_'+key]=values
                cols[tag+'_'+key]=mean(values)
                if not budget:cols['selected_'+key]=mean(values[i] for i in selected)
            mid=frames//2
            window=ix[mid:mid+11]
            rec=pics[window]
            for j,k in enumerate(window):
                if k<0:
                    rec[j,:2073600]=16
                    rec[j,2073600:]=128
            vision=tasks(ref,rec,frames=[0],ref_start=mid,steps=len(window)-1,psm=6 if m['scene']=='16' else 11)
            trace['deadline_tasks' if budget else 'tasks']=vision
            cols.update({('d50_' if budget else '')+k:v for k,v in vision.items()})
    row=dict(arch=m['arch'],height=h,width=w,fps=30,scene=m['scene'],video=m['name'],frames=frames,coded=n,
        planned_skips=0,encode_skips=frames-n,decoded=n,decoder_drops=0,encoded_fps=n/wall,
        kbps=8*sum(sizes)/1000/wall,peak_kbps=max(win)*.008,window_fail=sum(z>100000 for z in win),
        peak_bytes=max(sizes),over_picture=sum(z*30>100000 for z in sizes),service_ms=mean(service),
        p95_ms=float(np.percentile(service,95)),max_ms=max(service),receipt_fps=m['actual_fps'],
        delay_p50=float(np.percentile(delay,50)),delay_p95=float(np.percentile(delay,95)),delay_max=max(delay),
        read_MBps=sum(int(x['read_bytes']) for x in rows)/wall/1e6,
        write_MBps=sum(int(x['write_bytes']) for x in rows)/wall/1e6,
        **cols,src_sha256=sha(yuv),deco_sha256=digests[0],stream_sha256=m['obu_sha256'])
    (d/'scores.json').write_text(json.dumps(trace,indent=1))
    (d/'score.json').write_text(json.dumps(row,indent=1))
    return f"{d} {n} frames {row['kbps']:.2f} kb/s, {row['held_vmaf']:.3f} / {row['d50_vmaf']:.3f} VMAF"

