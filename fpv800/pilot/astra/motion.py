"""Causal camera-motion initial estimates for the established LK tracker.

Only display-ready decoded luma enters follow(). Truth is accessed separately
to evaluate the returned tracks. Cost includes all decoded candidates even if
the source has no corresponding corner. Compilation, scaling, reference work,
metric scoring and OCR / detector service are outside this LK timing.
"""
import time
import cv2 as cv
import numpy as np
from vision.score import W,H,corners,distance,LK,follow as source_follow
from pilot.astra.settings import MOTION

S=4
DIMS=(W//S,H//S)
COARSE=dict(winSize=(17,17),maxLevel=2,
            criteria=(cv.TERM_CRITERIA_EPS|cv.TERM_CRITERIA_COUNT,16,.05))
clock=time.perf_counter_ns

def estimate(a,b,method):
    aa=cv.resize(a,DIMS,interpolation=cv.INTER_AREA)
    bb=cv.resize(b,DIMS,interpolation=cv.INTER_AREA)
    if method=='phase':
        (dx,dy),confidence=cv.phaseCorrelate(np.float32(aa),np.float32(bb))
        if confidence<.12 or not np.isfinite([dx,dy]).all() or max(abs(dx),abs(dy))>48:return None
        return np.array([[1.,0.,S*dx],[0.,1.,S*dy]])
    if method not in ('similarity','translation'):raise ValueError(method)
    p=cv.goodFeaturesToTrack(aa,maxCorners=96,qualityLevel=.018,minDistance=12,blockSize=5)
    if p is None or len(p)<12:return None
    q,ok,_=cv.calcOpticalFlowPyrLK(aa,bb,p,None,**COARSE)
    ids=ok.ravel().astype(bool)&np.isfinite(q.reshape(-1,2)).all(1)
    p=p[ids].reshape(-1,2);q=q[ids].reshape(-1,2)
    if len(p)<12:return None
    if method=='translation':
        delta=q-p
        dx,dy=np.median(delta,axis=0)
        if max(abs(dx),abs(dy))>48 or np.mean(distance(delta,[dx,dy])<=3)<.4:return None
        return np.array([[1.,0.,S*dx],[0.,1.,S*dy]])
    matrix,mask=cv.estimateAffinePartial2D(p,q,method=cv.RANSAC,
                   ransacReprojThreshold=2.25,maxIters=80,confidence=.99,refineIters=5)
    if matrix is None or not np.all(np.isfinite(matrix)):return None
    if mask.sum()<max(10,.40*len(p)):return None
    if not (.86<=np.linalg.norm(matrix[0,:2])<=1.16 and matrix[0,0]>.83 and abs(matrix[0,1])<.26):return None
    # Correct the area-sampled pixel center offset when lifting the similarity.
    matrix[:,2]=matrix[:,2]*S+(1-matrix[:,:2].sum(1))*(S-1)/2
    center=np.array([W/2,H/2])
    if np.max(np.abs(matrix[:,:2]@center+matrix[:,2]-center))>48*S:return None
    return matrix

def lk(a,b,points,matrix):
    if matrix is None:return cv.calcOpticalFlowPyrLK(a,b,points,None,**LK)[:2]
    guess=cv.transform(points[:,None,:],matrix).reshape(-1,2)
    return cv.calcOpticalFlowPyrLK(a,b,points,guess,flags=cv.OPTFLOW_USE_INITIAL_FLOW,**LK)[:2]

def follow(seq,method=MOTION):
    start=clock()
    pts=corners(seq[0])
    path=[pts]
    good=np.ones(len(pts),dtype=bool)
    timers=dict(corners_ns=clock()-start,coarse_ns=[],lk_ns=[],step_ns=[],used=[])
    for a,b in zip(seq[:-1],seq[1:],strict=True):
        t0=clock()
        matrix=estimate(a,b,method) if method!='plain' and good.any() else None
        inverse=cv.invertAffineTransform(matrix) if matrix is not None else None
        t1=clock()
        if good.any():
            q,ok=lk(a,b,path[-1],matrix)
            good&=ok.ravel().astype(bool)&np.isfinite(q).all(1)
            good&=(q[:,0]>=0)&(q[:,0]<W)&(q[:,1]>=0)&(q[:,1]<H)
            q[~good]=path[-1][~good]
            back,ok=lk(b,a,q,inverse)
            good&=ok.ravel().astype(bool)&(distance(path[-1],back)<=1.5)
            path.append(q)
        else:path.append(path[-1])
        t2=clock()
        timers['coarse_ns'].append(t1-t0)
        timers['lk_ns'].append(t2-t1)
        timers['step_ns'].append(t2-t0)
        timers['used'].append(matrix is not None)
    return pts,np.stack(path,axis=1),good,timers

def compare(ref,measured):
    pts,path,good,timers=measured
    a,b=np.where(distance(ref[:,None,0],pts[None,:])<=4)
    keep=good[b]&(distance(path[b],ref[a]).max(axis=1)<=4)
    return dict(track_ref=len(ref),track_found=len(a),track_match=int(keep.sum()),track_windows=1)

def paired(src,out,method=MOTION):
    plain=follow(out,'plain')
    motion=follow(out,method)
    ref=source_follow(src,corners(src[0]))
    return compare(ref,plain),compare(ref,motion),plain[3],motion[3]
