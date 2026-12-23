import numpy as np
import cv2
cv2.setNumThreads(1)

class New:
    def __init__(self,w,h,mode):
        self.y=w*h
        self.w=w
        self.h=h
        self.out=np.empty(w*h*3//2,np.uint8)
        self.tmp=np.empty((h,w),np.uint8)
        # x kernel size, amount in sixteenths, limiter in code points,
        # motion threshold code. No chroma edits in any of these trials.
        self.op=mode[1] if mode[1].isalpha() else ''
        self.k,self.a,self.cap,self.gain=map(int,mode[1+len(self.op):].split('_'))
    def apply(self,raw):
        src=np.frombuffer(raw,dtype=np.uint8)
        y=src[:self.y].reshape(self.h,self.w)
        yo=self.out[:self.y].reshape(y.shape)
        self.out[self.y:]=src[self.y:]
        cv2.blur(y,(self.k,self.k),dst=self.tmp)
        cv2.addWeighted(y,1+self.a/16,self.tmp,-self.a/16,0,dst=yo)
        if self.cap:
            cv2.min(yo,cv2.add(y,self.cap),dst=yo)
            cv2.max(yo,cv2.subtract(y,self.cap),dst=yo)
        if self.op=='b':
            b=(yo.astype(np.int16)-y)[:,:848].reshape(30,16,53,16)
            mean=np.rint(b.mean(axis=(1,3),keepdims=True)).astype(np.int16)
            dx=(b-mean).reshape(480,848)
            yo[:,:848]=np.clip(y[:,:848]+dx,0,255)
        if self.op=='c':
            for plane in self.out[self.y:].reshape(2,240,427):
                cv2.blur(plane,(13,13),dst=plane)
        return memoryview(self.out),self.gain
