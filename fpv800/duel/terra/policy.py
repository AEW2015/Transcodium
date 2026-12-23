"""External-memory contender. Native 854x480 at 30 Hz, H image and LPDDR4.

apply() takes exactly one current native I420 picture. Its returned memoryview
is borrowed until the next call. Key decisions always inspect the original.
One instance per stream. No decoder state or reference pixels leave the FPGA.
"""
import ctypes as ct
from pathlib import Path
import numpy as np

W,H = 854,480
SIZE=W*H*3//2
_filter=ct.CDLL(str(Path(__file__).with_name("condition.so"))).band
_filter.argtypes=ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_int,ct.c_int
_filter.restype=ct.c_int

class Policy:
    def __init__(self,w,h):
        if (w,h)!=(W,H):
            raise ValueError("expected 854x480 I420")
        self.buf=np.empty(SIZE,np.uint8)
        self.address=self.buf.ctypes.data
        self.view=memoryview(self.buf).toreadonly()
        self.prev=None
        self.activity=None

    def apply(self,raw):
        src=np.frombuffer(raw,np.uint8)
        if src.size!=SIZE:
            raise ValueError("wrong size of native I420 picture")
        source=src.ctypes.data
        if abs(source-self.address)<SIZE:
            raise ValueError("source aliases scratch output")
        y=src[:W*H].reshape(H,W)
        sig=y[4::8,4::8].astype(np.int16)
        diff=10 if self.prev is None else float(np.abs(sig-self.prev).mean())
        temporal=diff if self.activity is None else .625*self.activity+.375*diff
        # Spatial activity estimates the amount of local detail. The temporal
        # estimate changes slowly so a single unusual frame has limited impact.
        dx=y[4:476:8,:846:8].astype(np.int16)+y[4:476:8,8:854:8]
        dy=y[:472:8,4:850:8].astype(np.int16)+y[8:480:8,4:850:8]
        spatial=float(np.minimum(16,np.abs(sig[:59,:106]-((dx+dy+2)>>2))).mean())
        strength=max(2,min(10,int(2+.6*spatial+.24*temporal)))
        gain=5 if temporal>11 else 9
        if _filter(source,self.address,strength,2*strength,3):
            raise RuntimeError("luma conditioning failed")
        self.prev=sig
        self.activity=temporal
        return self.view,gain
