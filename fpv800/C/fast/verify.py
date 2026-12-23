"""Compare every LPC7 input byte, before and after reuse. No ioctls."""
import argparse
import csv
import ctypes as ct
import hashlib
import importlib
import json
import os
from pathlib import Path
import resource
import sys
from time import perf_counter_ns

for var in ("OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","OMP_NUM_THREADS"):
    os.environ[var]="1"
import numpy as np
import cv2
cv2.setNumThreads(1)

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
from B.camera_prep import HostArea480

compare=ct.CDLL(None).memcmp
compare.argtypes=[ct.c_void_p,ct.c_char_p,ct.c_size_t]
compare.restype=ct.c_int
LENGTH=3133440


def sha(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def reject(fn,*args):
    try:fn(*args)
    except (TypeError,ValueError,BufferError):return
    raise RuntimeError("accepted invalid native input")


def resize360(raw):
    parts=[]
    for off,s in ((0,1),(2073600,2),(2592000,2)):
        frame=np.frombuffer(raw,np.uint8,2073600//s**2,off).reshape(1080//s,-1)
        parts.append(cv2.resize(frame,(640//s,360//s),interpolation=cv2.INTER_AREA).tobytes())
    return b"".join(parts)


def sample(fn,*args):
    before=resource.getrusage(resource.RUSAGE_THREAD).ru_minflt
    start=perf_counter_ns()
    result=fn(*args)
    elapsed=(perf_counter_ns()-start)*1e-6
    faults=resource.getrusage(resource.RUSAGE_THREAD).ru_minflt-before
    return result,elapsed,faults


def run(layout):
    candidate=importlib.import_module(layout+".fast.pack")
    stock=importlib.import_module(layout+".lpc7"+layout.lower())
    assert bool(stock.np is not None)
    reject(candidate.Tiler,960,540)
    results=[]
    cases=[]
    prep=HostArea480()
    for w,h in stock.SHAPES:
        size=w*h*3//2
        fast=candidate.Tiler(w,h)
        scratch=fast.pack(bytes(size))
        address=ct.addressof(scratch)
        assert len(scratch)==ct.sizeof(scratch)==LENGTH
        reject(fast.pack,bytes(size-1))
        reject(fast.pack,bytes(size+1))
        reject(fast.pack,memoryview(scratch).cast("B")[:size])
        reject(fast.pack,memoryview(bytes(size*2))[::2])
        other=candidate.Tiler(w,h)
        assert ct.addressof(other.pack(bytes(size)))!=address
        def check(raw,want):
            got=fast.pack(raw)
            assert got is scratch and ct.addressof(got)==address
            assert compare(got,want,LENGTH)==0
        data=np.random.default_rng(2402).integers(0,256,size,dtype=np.uint8)
        for raw in (bytes(size),data,bytes([255])*size,bytearray(data),memoryview(b"abc"+bytes(data)+b"def")[3:-3],bytes(size)):
            want=stock.pack(raw,w,h)
            check(raw,want)
        stock.np=None
        try: check(data,stock.pack(data,w,h))
        finally: stock.np=np
        print(layout,h,"PASS input guards, isolation, edges, scalar oracle",flush=True)
        def stream(tag,metadata,reader):
            # Alternate call order to reduce warm-cache bias. Only the pack
            # calls are timed. Byte comparison and capture replay are outside.
            rec=[]; actual=hashlib.sha256()
            for i,native in enumerate(reader):
                actual.update(native)
                if i%2:
                    want,b,bf=sample(stock.pack,native,w,h)
                    got,a,af=sample(fast.pack,native)
                else:
                    got,a,af=sample(fast.pack,native)
                    want,b,bf=sample(stock.pack,native,w,h)
                assert got is scratch and ct.addressof(got)==address
                assert compare(got,want,LENGTH)==0,(tag,i)
                del want
                rec.append((b,a,bf,af))
            assert actual.hexdigest()==metadata["native_sha256"],tag
            assert len(rec)==len(metadata["source_frames"])
            cases.append(dict(group=tag,width=w,height=h,frames=len(rec),native_sha256=actual.hexdigest()))
            return rec
        def files():
            batch=[]
            for i in range(1,17):
                scene=f"{i:02d}"
                meta=json.loads((ROOT/f"evidence/boardC/C-{h}p30/{scene}/encode.json").read_text())
                path=ROOT/f"work/{scene}-{h}p30-30.i420"
                with path.open("rb") as f:
                    records=(memoryview(f.read(size)) for _ in range(30))
                    batch.extend(stream("file-"+scene,meta,records))
            return batch
        def camera(group):
            p=ROOT/f"evidence/{group}/C-{h}p30/cam"
            meta=json.loads((p/"encode.json").read_text())
            assert meta["live"] and meta["height"]==h
            if h==480: assert meta["capture"]["library_sha256"]==sha(ROOT/"B/build/camera_area.so")
            convert=prep if h==480 else resize360
            selected=set(meta["source_frames"])
            with (p/"live.i420").open("rb") as f:
                def seq():
                    for i in range(meta["timeline"]):
                        raw=f.read(3110400)
                        assert len(raw)==3110400
                        if i in selected:yield convert(raw)
                return stream(group,meta,seq())
        def append(tag,samples):
            mat=np.asarray(samples)
            rec=dict(group=tag,layout=layout,width=w,height=h,frames=len(samples))
            for k,name in enumerate(("stock","tiler")):
                rec[name+"_median_ms"],rec[name+"_p95_ms"]=np.percentile(mat[:,k],[50,95]).round(6)
                rec[name+"_minor_faults"]=int(mat[:,k+2].sum())
            results.append(rec)
            print(rec,flush=True)
        append("16-files",files())
        groups=["boardC-live1","confirmC-ram2"] if h==360 else [
            "boardC-live3","boardC-endurance","confirmC-ram1","confirmC-ram3"]
        for g in groups:append(g,camera(g))
    records=dict(layout=layout,ts_sha256=sha(HERE/"verify.py"),tiler_so_sha256=sha(candidate.LIBRARY),
            adapter_sha256=sha(Path(candidate.__file__)),oracle_sha256=sha(Path(stock.__file__)),
            compared_frames=sum(q["frames"] for q in cases),envelope_bytes=LENGTH,
            peak_RSS_KiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            checks="Identical native stream digest and full neutral-padded transport bytes against stock pack",cases=cases)
    (HERE/f"verify-{layout}.json").write_text(json.dumps(records,indent=2)+"\n")
    with (HERE/f"speed-{layout}.csv").open("w",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
    print("PASS",layout,records["compared_frames"],"frames",records["peak_RSS_KiB"],"KiB peak RSS")


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("layout",choices=("C","D"))
    if not __debug__:raise RuntimeError("tests require assertions")
    run(ap.parse_args().layout)
