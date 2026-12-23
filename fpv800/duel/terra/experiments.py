"""Fixed rate-control preconditions under test. No spatial resampling."""
import numpy as np
import cv2
cv2.setNumThreads(1)

class Trial:
    def __init__(self,w,h,mode):
        self.w=w
        self.h=h
        self.y=w*h
        self.mode=mode
        self.output=np.empty(self.y*3//2,np.uint8)
        self.pad=np.empty((h,w),np.uint8)
        u=np.arange(256)-128
        # Chroma deadzone on the weak colors. Preserve saturated regions.
        self.lut=np.uint8(128+np.rint(np.sign(u)*np.maximum(np.abs(u)-6,0)))
        self.lut2=np.uint8(np.clip(128+np.rint(u*.55),0,255))
        self.lut3=np.uint8(128+np.rint(np.sign(u)*np.maximum(np.abs(u)-10,0)))
        self.lut4=np.uint8(128+np.rint(np.sign(u)*np.maximum(np.abs(u)-3,0)))

    def apply(self,raw):
        src=np.frombuffer(raw,np.uint8)
        if src.size!=self.output.size:raise ValueError("expected native I420")
        v=self.mode.split('+')
        gain=9
        if v[0]=='raw':return memoryview(src),gain
        y=src[:self.y].reshape(self.h,self.w)
        yo=self.output[:self.y].reshape(y.shape)
        uv=src[self.y:].reshape(-1,self.w//2)
        uvo=self.output[self.y:].reshape(uv.shape)
        if 'c6' in v:cv2.LUT(uv,self.lut,dst=uvo)
        elif 'c10' in v:cv2.LUT(uv,self.lut3,dst=uvo)
        elif 'c3' in v:cv2.LUT(uv,self.lut4,dst=uvo)
        elif 'h' in v:cv2.LUT(uv,self.lut2,dst=uvo)
        else:uvo[:]=uv
        if 's' in v:
            cv2.blur(y,(13,13),dst=self.pad)
            cv2.addWeighted(y,1.45,self.pad,-.45,0,dst=yo)
        elif 'm' in v:
            cv2.blur(y,(25,25),dst=self.pad)
            cv2.addWeighted(y,1.45,self.pad,-.45,0,dst=yo)
        elif 'l' in v:
            cv2.blur(y,(21,21),dst=self.pad)
            cv2.addWeighted(y,.80,self.pad,.20,0,dst=yo)
        else:yo[:]=y
        return memoryview(self.output),gain
