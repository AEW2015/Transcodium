"""Native 480p I420 display filter after decode and visible crop, before bicubic resize.
The output borrows the filter instance's buffer until its next call."""
from pathlib import Path
import ctypes as ct
import numpy as np
LIB=Path(__file__).resolve().with_name('post.so')
fun=ct.CDLL(str(LIB)).apply_filter
fun.argtypes=[ct.c_void_p]*3+[ct.c_int]*8
fun.restype=ct.c_int
DEFAULT=(2,32,14,1,48,1,8,12)
class Filter:
    def __init__(self,w=854,h=480,params=DEFAULT):
        if (w,h)!=(854,480):raise ValueError('requires cropped native 854x480 I420')
        self.out=np.empty(w*h*3//2,np.uint8);self.tmp=np.empty(w*h,np.uint8)
        self.addr=self.out.ctypes.data;self.buf=self.tmp.ctypes.data
        self.view=memoryview(self.out).toreadonly()
        self.params=tuple(params)
        r,c,a,s,u,t,b,k=self.params
        if r not in (0,2,3,4,5,6,8)or not (0<=c<=256 and 0<=a<=20 and 0<=s<=8 and 0<=u<=256 and t in (0,1,2,3,5) and -16<=b<=48 and 0<=k<=64):raise ValueError(params)
    def apply(self,native):
        data=np.frombuffer(native,dtype=np.uint8)
        if data.size!=self.out.size or np.shares_memory(data,self.out) or np.shares_memory(data,self.tmp):
            raise ValueError('expected one independent native I420 frame')
        if fun(data.ctypes.data,self.addr,self.buf,*self.params):raise RuntimeError('filter')
        return self.view
