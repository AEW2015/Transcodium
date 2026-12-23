"""Native luma preparation before LPC7. Reference pictures stay on the device."""
from shared import code,variant,entry,W,H,BYTES,BASE
import ctypes as ct
import numpy as np
from duel.sol.policy import _strength
adjust=ct.CDLL(str(BASE/'filter.so')).adjust
adjust.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_int,ct.c_void_p,ct.c_int]
adjust.restype=None
class Gain:
    def __init__(self,label):
        self.policy=entry('sol')
        self.gain,self.cost=code(label)
        self.kind=variant(label)
        self.samples=np.zeros((60,107),np.uint8)
        self.first=True
        self.recent=[]
        self.low=False
        if self.kind in ('r','a'):assert self.cost&15==15
    def select(self,key):
        if self.kind not in ('r','a'):return self.cost
        if key:
            self.recent.clear()
            self.low=False
        elif self.low and len(self.recent)>=8 and sum(self.recent[-8:])>8*2450:self.low=False
        elif not self.low and len(self.recent)==16 and sum(self.recent)<16*1800:self.low=True
        return (self.cost&240)|9 if self.low else self.cost
    def accept(self,n):
        if self.kind in ('r','a'):
            self.recent.append(n)
            if len(self.recent)>16:self.recent.pop(0)
    def apply(self,x):
        if self.kind in ('m','e','w','a'):
            data=np.frombuffer(x,dtype=np.uint8)
            assert data.size==BYTES and not np.shares_memory(data,self.policy.out)
            ptr=data.ctypes.data
            adjust(ptr,self.policy.address,ord('e' if self.kind=='a' else self.kind),_strength(ptr),self.samples.ctypes.data,int(self.first))
            self.first=False
            return self.policy.view,self.gain
        return self.policy.apply(x)[0],self.gain
