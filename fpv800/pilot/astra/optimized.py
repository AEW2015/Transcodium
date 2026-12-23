"""Byte-equivalent 2t14 AVX-512 specialization. Other profiles use frozen paths."""
import ctypes as ct
import numpy as np
from pilot.astra.receiver import Filter as Generic, HERE, GROUPS
from pilot.astra.settings import CURRENT
FAST=HERE/'fast.so'
APPLY=ct.CDLL(str(FAST)).apply_fast
APPLY.argtypes=[ct.c_void_p]*3
APPLY.restype=ct.c_int

class Filter(Generic):
    def apply(self,native_frame):
        if self.params!=CURRENT+(2,14):return super().apply(native_frame)
        data=np.frombuffer(native_frame,np.uint8)
        if data.size!=self.out.size or np.shares_memory(data,self.out) or np.shares_memory(data,self.tmp):
            raise ValueError('expected independent 854x480 I420 frame')
        self.mild_count=APPLY(data.ctypes.data,self.addr,self.buf)
        if not 0<=self.mild_count<=GROUPS:raise RuntimeError('native filter failed')
        return self.view
