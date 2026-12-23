"""Native-only I420 preconditioning. The on-chip F path owns motion and LAST."""
import cv2
import numpy as np

class Policy:
    def __init__(self, w=854, h=480, variant='base'):
        if (w,h)!=(854,480):
            raise ValueError('Expected 854x480')
        self.compiled=None
        self.adapt=variant.startswith('adapt')
        if self.adapt:
            from policy import Policy as Compiled
            self.compiled=Compiled(w,h)
            self.compiled.gain=int(variant[5:])
            return
        if variant.startswith('r'):
            from policy import Policy as Compiled
            self.compiled=Compiled(w,h)
            p=self.compiled
            p.radius,p.cap,p.amount,p.gain=map(int,variant[1:].split('_'))
            return
        cv2.setNumThreads(1)
        self.pixels=w*h
        self.out=np.empty(w*h*3//2,np.uint8)
        self.y=self.out[:self.pixels].reshape(h,w)
        self.blur=np.empty_like(self.y)
        self.cap=0
        self.small=np.empty_like(self.y)
        self.mid=1
        self.mode=variant
        self.gain=9
        self.uv_scale=1
        self.amount=0
        self.kernel=9
        for component in variant.split('_'):
            name=component[0]
            if name=='g':self.gain=int(component[1:])
            elif name=='c':self.cap=int(component[1:])
            elif name=='b' and component!='base':self.mid=int(component[1:])
            elif name=='u':self.uv_scale=int(component[1:])/100
            elif name=='a':self.amount=int(component[1:])/100
            elif name=='k':self.kernel=int(component[1:])
            elif component!='base': raise ValueError(component)
        self.lut=np.clip(np.rint((np.arange(256)-128)*self.uv_scale+128),0,255).astype(np.uint8)
    def apply(self,raw):
        if self.adapt:
            y=np.frombuffer(raw,dtype=np.uint8,count=854*480).reshape(480,854)
            c=np.s_[4:476:8,4:850:8]
            sides=y[4:476:8,:846:8].astype(np.int16)
            sides+=y[4:476:8,8::8]
            sides+=y[:472:8,4:850:8]
            sides+=y[8::8,4:850:8]
            delta=np.abs(y[c]-((sides+2)>>2))
            activity=int(np.minimum(delta,16).sum())
            amount=max(8,min(16,4+(2*activity+delta.size//2)//delta.size))
            self.compiled.amount=amount
            self.compiled.cap=2*amount
        if self.compiled is not None:return self.compiled.apply(raw)
        src=np.frombuffer(raw,np.uint8)
        p=self.pixels
        if src.size!=self.out.size: raise ValueError('bad I420 size')
        if not self.amount:
            self.out[:p]=src[:p]
        else:
            y=src[:p].reshape(self.y.shape)
            cv2.blur(y,(self.kernel,self.kernel),dst=self.blur)
            detail=y
            if self.mid>1:
                detail=cv2.blur(y,(self.mid,self.mid),dst=self.small)
            if self.cap:
                cv2.addWeighted(detail,self.amount,self.blur,-self.amount,128,dst=self.blur)
                cv2.min(self.blur,128+self.cap,dst=self.blur)
                cv2.max(self.blur,128-self.cap,dst=self.blur)
                cv2.addWeighted(y,1,self.blur,1,-128,dst=self.y)
            else:cv2.addWeighted(y,1+self.amount,self.blur,-self.amount,0,dst=self.y)
        if self.uv_scale==1:self.out[p:]=src[p:]
        elif self.uv_scale==0:self.out[p:].fill(128)
        else:cv2.LUT(src[p:].reshape(-1,1),self.lut,dst=self.out[p:].reshape(-1,1))
        return memoryview(self.out),self.gain
