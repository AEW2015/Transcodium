"""Offline B480 live capture replay. No board, camera, or new codec run."""
import ast
import ctypes as ct
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import statistics
from time import perf_counter_ns
import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
CAPTURE = HERE.parent / "evidence/board-live/B-480p30/cam"
WIDTH, HEIGHT = 854, 480


def conversion_function():
    # Isolate the actual resize function without importing the hardware stack.
    path = HERE.parent / "board_run.py"
    nodes = [n for n in ast.parse(path.read_text()).body
             if isinstance(n, ast.FunctionDef) and n.name == "convert"]
    if len(nodes) != 1:
        raise ValueError("Cannot locate board_run.convert")
    namespace = {"np":np, "cv2":cv2}
    exec(compile(ast.Module(body=nodes, type_ignores=[]),str(path),"exec"),namespace)
    return namespace["convert"]


class ReuseI420:
    """Consume the returned view before the next conversion on this instance."""
    def __init__(self, w, h):
        self.buffer = bytearray(w*h*3//2)
        self.view = memoryview(self.buffer).toreadonly()
        self.planes = []
        for s,offset in ((1,0),(2,w*h),(2,w*h*5//4)):
            shape = (h//s,w//s)
            dst = np.frombuffer(self.buffer,np.uint8,w*h//(s*s),offset).reshape(shape)
            self.planes.append((s,tuple(reversed(shape)),dst))

    def __call__(self, raw):
        for offset,(s,size,dst) in zip((0,2073600,2592000),self.planes,strict=True):
            src = np.frombuffer(raw,np.uint8,2073600//(s*s),offset).reshape(1080//s,1920//s)
            cv2.resize(src,size,dst=dst,interpolation=cv2.INTER_AREA)
        return self.view


class HostArea480:
    """One instance per thread. Accept a complete 1080p camera frame."""
    def __init__(self):
        if "avx2" not in Path("/proc/cpuinfo").read_text().split():
            raise RuntimeError("Requires x86 AVX2")
        self.prepare = ct.CDLL(str(HERE/"build/camera_area.so")).prepare_480
        self.prepare.argtypes = [ct.c_char_p,ct.c_void_p]
        self.prepare.restype = None
        self.dest = ct.create_string_buffer(WIDTH*HEIGHT*3//2)

    def __call__(self, raw):
        if type(raw) is not bytes or len(raw) != 3110400:
            raise ValueError("Expected 1920x1080 I420 bytes")
        self.prepare(raw,self.dest)
        return self.dest.raw


def main():
    desc = json.loads((CAPTURE/"encode.json").read_text())
    if desc["source_frames"] != list(range(90)) or not desc["live"]:
        raise ValueError("Expected the complete B480p30 live capture")
    with (CAPTURE/"live.i420").open("rb") as f:
        raw = [f.read(3110400) for _ in range(90)]
        if f.read(1) or len(raw[-1]) != 3110400:
            raise ValueError("Truncated or oversized camera input")
    convert = conversion_function()
    cv2.setNumThreads(1)
    original = lambda frame: convert(frame,WIDTH,HEIGHT)
    reference = [original(frame) for frame in raw]
    digest = hashlib.sha256(b"".join(reference)).hexdigest()
    if digest != desc["native_sha256"]:
        raise ValueError("Replayed bytes do not match the live encoder input")
    reuse = ReuseI420(WIDTH,HEIGHT)
    methods = [(1,original),(1,reuse),(2,original),(2,reuse),(1,HostArea480())]
    names = ["original_1","reuse_1","original_2","reuse_2","avx2_1"]
    timings = {name:defaultdict(list) for name in names}
    # Rotate order, warming each worker pool immediately before its 90-frame run.
    for turn in range(len(methods)):
        for shift in range(len(methods)):
            idx = (turn + shift) % len(methods)
            threads,fn = methods[idx]
            cv2.setNumThreads(threads)
            for frame in raw[:3]:
                fn(frame)
            for j,frame in enumerate(raw):
                start = perf_counter_ns()
                output = fn(frame)
                stop = perf_counter_ns()
                if output != reference[j]:
                    raise ValueError(f"Different input for {names[idx]} at frame {j}")
                timings[names[idx]][j].append((stop-start)/1e6)
    cases = {}
    for name,records in timings.items():
        sample = [t for times in records.values() for t in times]
        cases[name] = dict(median_ms=statistics.median(sample),p95_ms=float(np.percentile(sample,95)),
                samples=len(sample),all_pixels_equal=True)
    # Sensitivity only. Preserve selected frames, DMA, codec bytes and other
    # overhead. A median improvement cannot remove more than the measured
    # interval between camera dequeue and ioctl entry.
    with (CAPTURE/"stream.csv").open() as f:
        stamps = list(csv.DictReader(f))
    for name,records in timings.items():
        finishes,changes = [],[]
        link = 0.
        zero = int(stamps[0]["start_ns"])
        for j,r in enumerate(stamps):
            origin = (int(r["start_ns"])-zero)/1e6
            before = (int(r["ioctl_start_ns"])-int(r["start_ns"]))/1e6
            delta = statistics.median(timings["original_1"][j])-statistics.median(records[j])
            change = min(delta,before)
            changes.append(change)
            ready = (int(r["done_ns"])-zero)/1e6-change
            link = max(link,ready)+int(r["bytes"])*.01
            finishes.append(link-origin)
        cases[name].update(paired_median_saved_ms=statistics.median(changes),
                           modeled_late_50ms=sum(x>50 for x in finishes),
                           modeled_delay_p95_ms=float(np.percentile(finishes,95)))
    print(json.dumps(dict(opencv=cv2.__version__,numpy=np.__version__,
          native_sha256=digest,frames=len(raw),cases=cases,
          scope="Offline 1080p to 854x480 INTER_AREA resize only. Live latency changes are sensitivity estimates."),
          indent=2))


if __name__ == "__main__":
    main()
