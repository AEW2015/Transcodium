"""Sol's native 480p F conditioner. No frame history or reference transport.

Call once after key selection and native preparation, before F packing.
The read-only memoryview aliases the object's private output until next call.
"""
import ctypes as ct
from pathlib import Path
import numpy as np

_lib=ct.CDLL(str(Path(__file__).resolve().with_name('detail.so')))
_strength=_lib.strength
_strength.argtypes=[ct.c_void_p]
_strength.restype=ct.c_int
_detail=_lib.detail
_detail.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_int,ct.c_int]
_detail.restype=ct.c_int

class Policy:
    def __init__(self,w,h):
        if (w,h)!=(854,480):
            raise ValueError('Sol requires native 854x480 I420')
        self.out=np.empty(w*h*3//2,dtype=np.uint8)
        self.address=self.out.ctypes.data
        self.view=memoryview(self.out).toreadonly()
        # Fixed imaging path, with an adaptive 7x7 unsharp mask.
        # The amount and cap are set together from the current frame.
        self.radius,self.gain=3,5
        self.amount=self.cap=0
    def apply(self,raw):
        yuv=np.frombuffer(raw,dtype=np.uint8)
        if yuv.size!=self.out.size or np.shares_memory(yuv,self.out):
            raise ValueError('expected a new, complete 854x480 I420 source')
        addr=yuv.ctypes.data
        amount=self.amount or _strength(addr)
        cap=self.cap or 2*amount
        if _detail(addr,self.address,self.radius,cap,amount):
            raise RuntimeError('native detail preparation failed')
        return self.view,self.gain
