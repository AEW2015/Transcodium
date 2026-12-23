"""Isolate logged timing intervals and replay allocation sensitivity offline."""
import csv,hashlib,json,os,resource,statistics,subprocess,sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]


def percentile(seq,p):
    seq=sorted(seq)
    x=(len(seq)-1)*p/100
    i=int(x)
    return round(seq[i]+(x-i)*(seq[min(i+1,len(seq)-1)]-seq[i]),6)


def describe(values,key,output):
    output[key+"_median_ms"]=percentile(values,50)
    output[key+"_p95_ms"]=percentile(values,95)


def csvfile(name,rows):
    with (HERE/name).open("w",newline="") as f:
        fields=list(dict.fromkeys(k for row in rows for k in row))
        w=csv.DictWriter(f,fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def traces():
    out=[]
    for group,h in (("boardC-live3",480),("boardC-live4",480),("boardC-endurance",480),
                   ("confirmC-ram1",480),("confirmC-ram3",480),("confirmC-ram2",360)):
        p=ROOT/f"evidence/{group}/C-{h}p30/cam"
        m=json.loads((p/"encode.json").read_text())
        assert hashlib.sha256((p/"stream.csv").read_bytes()).hexdigest()==m["trace_sha256"]
        with (p/"stream.csv").open() as f: records=list(csv.DictReader(f))
        logged=m["capture"]["raw"]
        selected=m["source_frames"]
        values=[]
        for row,idx in zip(records,selected,strict=True):
            r=logged[idx]
            start=int(row["start_ns"])
            assert start==r["dequeue_ns"] and int(row["camera_id"])==r["frame_id"]
            entered=int(row["ioctl_start_ns"])
            ready=int(row["done_ns"])
            assert start<=entered<=ready
            val=dict(pre_ioctl=(entered-start)*1e-6,dma=float(row["dma_ms"]),ready=(ready-start)*1e-6)
            if "stored_ns" in r:
                assert start<=r["stored_ns"]<=entered
                val.update(dequeue_to_stored=(r["stored_ns"]-start)*1e-6,
                           stored_to_ioctl=(entered-r["stored_ns"])*1e-6)
            values.append(val)
        case=dict(group=group,height=h,source_frames=len(logged),submitted=len(values),
                  resize=m["capture"]["resize"],resize_sha256=m["capture"].get("library_sha256",""))
        for key in values[0]: describe([v[key] for v in values],key,case)
        out.append(case)
    csvfile("timestamps.csv",out)


def child():
    sys.path.insert(0,str(ROOT))
    from C.fast.pack import Tiler
    from C import lpc7c
    w,h=854,480
    with (ROOT/"work/01-480p30-30.i420").open("rb") as f: src=f.read(w*h*3//2)
    fast=Tiler(w,h)
    stock=lambda: lpc7c.pack(src,w,h)
    reuse=lambda: fast.pack(src)
    assert stock()==reuse().raw
    before=lambda:resource.getrusage(resource.RUSAGE_THREAD).ru_minflt
    elapsed={"stock":[],"reuse":[]}
    faults={"stock":[],"reuse":[]}
    for t in range(200):
        for name,fn in ([("stock",stock),("reuse",reuse)] if t%2==0 else [("reuse",reuse),("stock",stock)]):
            b=before()
            now=time.perf_counter_ns()
            item=fn()
            pause=time.perf_counter_ns()-now
            del item
            if t>=20:
                faults[name].append(before()-b)
                elapsed[name].append(pause/1e6)
    rec=dict(policy=os.environ.get("GLIBC_TUNABLES","default"),frames=180)
    for key in elapsed:
        describe(elapsed[key],key,rec)
        rec[key+"_median_minor_faults"]=statistics.median(faults[key])
    print(json.dumps(rec))


def controls():
    result=[]
    for threshold in (None,131072,8388608,"8388608:glibc.malloc.trim_threshold=16777216"):
        env=dict(os.environ,OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1")
        if threshold is not None:env["GLIBC_TUNABLES"]="glibc.malloc.mmap_threshold="+str(threshold)
        result.append(json.loads(subprocess.check_output([sys.executable,"-B",__file__,"child"],env=env)))
    csvfile("allocation.csv",result)


if __name__=="__main__":
    assert __debug__
    if "child" in sys.argv: child()
    else:
        traces()
        controls()
