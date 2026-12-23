"""Single-frame 854x480 I420 postprocessor. The output is borrowed until the next call."""
from pathlib import Path
import ctypes as ct
import sys
import numpy as np
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
from pilot.astra.settings import CURRENT,MILD,TRACK,PARAMS
from again.terra.receiver import Filter as Frozen, LIB as OLD_LIB
LIB=HERE/'adaptive.so'
native=ct.CDLL(str(LIB)).apply_region
native.argtypes=[ct.c_void_p]*3+[ct.c_int]*2
native.restype=ct.c_int
GROUPS=(480//4)*(854//16)+(480//16-1)*((854+3)//4)
DEFAULT=CURRENT

class Filter(Frozen):
    def __init__(self,w=854,h=480,params=PARAMS):
        p=tuple(params)
        self.local=len(p)==10
        if self.local:
            if p[:8]!=CURRENT or any(type(x)!=int for x in p[-2:]) or not 0<=p[8]<=7 or not 0<=p[9]<=2048:
                raise ValueError('invalid region filter')
        super().__init__(w,h,p[:8])
        self.params=p
        self.mild_count=None

    def apply(self,native_frame):
        if not self.local:return super().apply(native_frame)
        data=np.frombuffer(native_frame,np.uint8)
        if data.size!=self.out.size or np.shares_memory(data,self.out) or np.shares_memory(data,self.tmp):
            raise ValueError('expected independent native I420 frame')
        self.mild_count=native(data.ctypes.data,self.addr,self.buf,*self.params[8:])
        if not 0<=self.mild_count<=GROUPS:raise RuntimeError('filter failed')
        return self.view
