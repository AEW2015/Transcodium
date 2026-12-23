#!/usr/bin/env python3
"""Causal scene changes and key recovery on the host, before hardware submission.

One instance per stream. Only call accept after a verified successful submission.
Use frame indices within this instance for feedback. Pass the complete native
I420 picture to select to enable the automatic scene-change decision.
"""
from collections import deque
from statistics import median


def signature(geometry,native):
    """Owned samples at 8-pixel luma spacing and collocated 4:2:0 chroma."""
    import numpy as np
    w,h=geometry
    if (w,h) not in ((640,360),(854,480)):
        raise ValueError('expected native 640x360 or 854x480')
    src=np.frombuffer(native,dtype=np.uint8)
    if src.size!=w*h*3//2: raise ValueError('invalid native I420 length')
    y=src[:w*h].reshape(h,w)[4::8,4::8]
    uv=src[w*h:].reshape(2,h//2,w//2)[:,2::4,2::4]
    out=np.empty((3,*y.shape),dtype=np.int16)
    out[0]=y
    out[1:]=uv
    return out


def difference(prev,current,history):
    """Combine luma change, chroma change, spatial extent and recent motion."""
    delta=abs(current-prev)
    y=delta[0]
    n=y.size
    score=(float(y.sum())+.75*float(delta[1:].sum()))/n
    extent=float((y>22).sum())/n
    normal=median(history) if history else 0.
    # Resist fast continuous motion. Require a larger absolute score until
    # three recent comparisons exist. Never inspect future pictures.
    threshold=max(38.,1.8*normal) if len(history)>=3 else 55.
    return score,extent,threshold


class KeyPolicy:
    """Count committed pictures. Limit repair-only repeats to one per retry period."""
    def __init__(self,period=30,retry=3,*,auto_cut=True):
        if type(period) is not int or period<1:raise ValueError('key interval')
        if type(retry) is not int or retry<1:raise ValueError('retry interval')
        self.period=period
        self.retry=retry
        self.auto_cut=auto_cut
        self.count=0
        self.invalidate()

    def invalidate(self):
        self.geometry=None
        self.last=None
        self.epoch=self.count
        self.ack=-1
        self.lost=-1
        self.repair=None
        self.pending=False
        self._signature=None
        self._history=deque(maxlen=8)
        self._proposal=None
        self._cut=-4
        self.reason=None
        self.score=self.extent=self.threshold=None

    def _valid(self,index):
        return type(index) is int and self.epoch<=index<self.count

    def notify_loss(self,frame_index):
        """Report an already submitted missing packet. Deduplicate stale feedback."""
        if not self._valid(frame_index) or frame_index<=max(self.lost,self.ack):
            return False
        self.lost=frame_index
        self.pending=True
        return True

    def acknowledge(self,frame_index):
        """Confirm an independently decoded key, using its encoded picture index."""
        if (not self._valid(frame_index) or frame_index!=self.last or
                frame_index<=max(self.lost,self.ack)):
            return False
        self.ack=frame_index
        self.pending=False
        self.repair=None
        return True

    def select(self,geometry,native=None,*,request=False,scene_cut=False):
        """Call once after handling feedback and before packing each candidate."""
        if request:self.pending=True
        same=self.geometry==geometry
        current=signature(geometry,native) if self.auto_cut and native is not None else None
        self.score=self.extent=self.threshold=None
        detected=False
        if same and self._signature is not None and current is not None:
            self.score,self.extent,self.threshold=difference(self._signature,current,self._history)
            detected=(self.score>=self.threshold and self.extent>=.50 and self.count-self._cut>=3)
        if self.last is None: reason='startup'
        elif not same: reason='geometry'
        elif scene_cut: reason='forced_cut'
        elif detected: reason='cut'
        elif self.pending and self.repair is None: reason='request'
        elif self.pending and self.count-self.repair>=self.retry: reason='retry'
        elif self.count-self.last>=self.period: reason='periodic'
        else: reason='inter'
        self.reason=reason
        self._proposal=(geometry,current,reason)
        return reason!='inter'

    def accept(self,geometry,key):
        """Commit the selected picture only after hardware and OBU checks pass."""
        if self._proposal is None or self._proposal[0]!=geometry:
            raise ValueError('select and accept must use the same geometry')
        _,current,reason=self._proposal
        if reason!='inter' and not key:raise ValueError('required key missing')
        if self.geometry!=geometry or current is None:
            self._history.clear()
            if self.geometry is not None and self.geometry!=geometry:
                self.epoch=self.count
                self.ack=self.lost=-1
        if reason in ('cut','forced_cut'):
            self._cut=self.count
            self._history.clear()
        elif self.score is not None:
            self._history.append(self.score)
        self.geometry=geometry
        self._signature=current
        if key:
            self.last=self.count
            if self.pending:self.repair=self.count
        self.count+=1
        self._proposal=None


def schedule(stream,geometry,*,period=30,retry=3,losses=(),delay=2,auto_cut=True):
    """Model loss indications and key acknowledgments arriving delay ticks later."""
    if delay<1: raise ValueError('feedback delay must be positive')
    policy=KeyPolicy(period,retry,auto_cut=auto_cut)
    feedback={}
    for j,native in enumerate(stream):
        event=feedback.get(j)
        if event:
            index=j-delay
            (policy.notify_loss if event=='loss' else policy.acknowledge)(index)
        key=policy.select(geometry,native)
        policy.accept(geometry,key)
        dropped=j in losses
        if dropped or key:
            feedback[j+delay]='loss' if dropped else 'ack'
        yield dict(frame=j,key=key,reason=policy.reason,lost=dropped,feedback=event,
                   pending=policy.pending,score=policy.score,extent=policy.extent,threshold=policy.threshold)


def read_native(path,w,h):
    size=w*h*3//2
    with open(path,'rb') as f:
        while data:=f.read(size):
            if len(data)!=size:raise ValueError('partial final frame')
            yield data


if __name__=='__main__':
    import argparse,json
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('input')
    p.add_argument('width',type=int)
    p.add_argument('height',type=int)
    p.add_argument('--loss',type=int,nargs='*',default=[])
    p.add_argument('--delay',type=int,default=2)
    p.add_argument('--period',type=int,default=30)
    p.add_argument('--retry',type=int,default=3)
    p.add_argument('--no-cut',action='store_true')
    a=p.parse_args()
    records=list(schedule(read_native(a.input,a.width,a.height),(a.width,a.height),
                          losses=a.loss,delay=a.delay,period=a.period,retry=a.retry,auto_cut=not a.no_cut))
    print(json.dumps(dict(frames=len(records),keys=[r['frame'] for r in records if r['key']],
                          events=[r for r in records if r['key'] or r['feedback'] or r['lost']]),indent=2))
