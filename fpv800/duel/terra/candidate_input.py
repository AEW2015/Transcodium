"""Pure and adaptive contrast candidates on the same host AVX2 kernel."""
import ctypes as ct
from pathlib import Path
import numpy as np

LIB=ct.CDLL(str(Path(__file__).with_name("condition.so"))).condition
LIB.argtypes=(ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_int)
LIB.restype=ct.c_int
BAND=ct.CDLL(str(Path(__file__).with_name("condition.so"))).band
BAND.argtypes=(*LIB.argtypes,ct.c_int)
BAND.restype=ct.c_int

class Candidate:
    def __init__(self,w,h,mode):
        assert (w,h)==(854,480)
        self.out=np.empty(854*480*3//2,np.uint8)
        self.mode=mode
        self.prev=None
        self.activity=None
    def apply(self,raw):
        src=np.frombuffer(raw,np.uint8)
        if src.size!=self.out.size:raise ValueError("native input size")
        sig=src[:854*480].reshape(480,854)[4::8,4::8].astype(np.int16)
        diff=10 if self.prev is None else float(np.abs(sig-self.prev).mean())
        self.prev=sig
        if self.activity is None:self.activity=diff
        else:self.activity=.625*self.activity+.375*diff
        m=self.activity
        tap=None
        if self.mode.startswith('edge') or self.mode.startswith('blend') or self.mode.startswith('plain'):
            y=src[:854*480].reshape(480,854)
            dx=y[4:476:8,:846:8].astype(np.int16)+y[4:476:8,8:854:8]
            dy=y[:472:8,4:850:8].astype(np.int16)+y[8:480:8,4:850:8]
            activity=float(np.minimum(16,np.abs(sig[:59,:106]-((dx+dy+2)>>2))).mean())
            tap=int(self.mode[-1])
            if tap==1:tap=None
            if self.mode.startswith('edge'):
                strength=max(3,min(9,int(3+activity)))
                gain=5 if m>11 else 9
            elif self.mode.startswith('blend'):
                strength=max(2,min(10,int(2.0+.6*activity+.24*m)))
                gain=5 if m>11 else 9
            else:
                strength=8
                gain=5
            limit=2*strength
        elif self.mode=='adapt':
            strength=max(1,min(10,1+int(m*.55)))
            limit=8+strength
            gain=5 if m>=12 else 9
        elif self.mode=='strong':
            strength=max(2,min(12,3+int(m*.60)))
            limit=10+strength
            gain=5 if m>=12 else 9
        elif self.mode=='mild':
            strength=max(1,min(8,int(m*.54)))
            limit=8+strength
            gain=5 if m>=12 else 9
        else:
            strength,limit,gain=map(int,self.mode.split('_'))
        if tap:
            if BAND(src.ctypes.data,self.out.ctypes.data,strength,limit,tap):raise ValueError('filter')
        elif LIB(src.ctypes.data,self.out.ctypes.data,strength,limit):raise ValueError('filter')
        return memoryview(self.out),gain
