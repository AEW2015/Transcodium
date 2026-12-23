"""Unsplit LPC7 external-memory adapter. Caller retains LAST until success."""
from pathlib import Path
import importlib.util
import struct
try:
    import numpy as np
except ImportError:
    np=None

spec=importlib.util.spec_from_file_location('fpvb_encoder',Path(__file__).with_name('encode.py'))
encoder=importlib.util.module_from_spec(spec)
spec.loader.exec_module(encoder)
SHAPES=((640,360),(854,480),(960,540),(1280,720),(1920,1080))
FPS=(30,24,20,15)
_FILL=memoryview(b'\x80'*3133440)
_ZERO=memoryview(bytes(524288))
def frame_id(index,w,h,fps=30):
    if not 0<=index<2**56: raise ValueError('frame index out of range')
    return (SHAPES.index((w,h)) + 8*FPS.index(fps))<<56 | index

def geometry(fid):
    if not 0<=fid<2**61 or ((fid>>56)&7)>=len(SHAPES): raise ValueError('invalid B profile')
    return SHAPES[(fid>>56)&7]

def transactions(raw,w,h,previous_ref=None):
    if len(raw)!=w*h*3//2 or (w,h) not in SHAPES: raise ValueError('incorrect native input size')
    cols,rows=(w+63)//64,(h+63)//64
    n=cols*rows*16
    key=previous_ref is None
    if key: previous_ref=bytes(n*272)
    if len(previous_ref)!=n*272: raise ValueError('bad LAST reference size')
    def split(data):
        stride=1920*656
        data=memoryview(data)
        parts=[]
        for i,j in enumerate(range(0,len(data),stride)):
            body=data[j:j+stride]
            header=struct.pack('<I',0x30425046+int(key)+(i<<24))
            parts.append(b''.join((header,body,_FILL[4+len(body):])))
        return parts
    if np is None:
        dst=bytearray()
        part=0
        for sy in range(rows):
            for sx in range(cols):
                for b in range(16):
                    x=sx*64+(b&1)*16+(b&4)*8
                    y=sy*64+(b&2)*8+(b&8)*4
                    for s,off in ((1,0),(2,w*h),(2,w*h*5//4)):
                        for j in range(y//s,(y+16)//s):
                            start=off+j*(w//s)
                            r=raw[start+x//s:start+min(x+16,w)//s] if j<h//s else b''
                            dst.extend(bytes(r).ljust(16//s,b'\x80'))
                    dst.extend(previous_ref[part:part+272])
                    part+=272
        return split(dst)
    # Adapt A's vectorized native block tiler. Keep all reference records opaque.
    data=np.empty(n*656,dtype=np.uint8)
    dst=np.frombuffer(data,dtype=np.uint8,offset=0,count=n*656).reshape(n,656)
    for s,off,l in ((1,0,0),(2,w*h,256),(2,w*h*5//4,320)):
        plane=np.frombuffer(raw,np.uint8,count=w*h//s**2,offset=off).reshape(h//s,w//s)
        raster=np.full((rows*64//s,cols*64//s),128,dtype=np.uint8)
        raster[:h//s,:w//s]=plane
        side=16//s
        blocks=raster.reshape(rows,2,2,side,cols,2,2,side).transpose(0,4,1,5,2,6,3,7)
        dst[:,l:l+side*side].reshape(blocks.shape)[:]=blocks
    dst[:,384:]=np.frombuffer(previous_ref,np.uint8).reshape(n,272)
    return split(data)

def combine(envelopes,fid):
    w,h=geometry(fid)
    nblocks=((w+63)//64)*((h+63)//64)*16
    count=(nblocks+1919)//1920
    if len(envelopes)!=count: raise ValueError('B segment count')
    unit=264 if count>1 else 272
    key=None
    ref=bytearray()
    for i,envelope in enumerate(envelopes):
        nb=min(nblocks-i*1920,1920)
        ref_size=nb*unit
        if len(envelope)!=524288: raise ValueError('wrong B envelope size')
        magic,length,reserved=struct.unpack_from('<IIQ',envelope,524272)
        if magic!=0x37525043 or reserved or not ref_size+16<=length<=524272:
            raise ValueError('bad LPC7 trailer')
        frame,n,flags,q,profile=struct.unpack_from('<QHBBI',envelope,length-16)
        if key is None: key=flags&1
        if frame!=fid or profile!=0x42383030 or q!=160 or flags!=((i<<1)|key):
            raise ValueError('wrong B frame ID, segment, reference mode or profile')
        if (i==count-1)!=(0<n<=8192) or n>8192 or length!=ref_size+16+((n+7)//8)*8:
            raise ValueError('B tile length mismatch')
        if any(envelope[ref_size+n:length-16]) or not envelope.startswith(_ZERO[:524272-length],length):
            raise ValueError('B envelope padding')
        data=memoryview(envelope)[:ref_size]
        if unit==272: ref=bytes(data)
        elif np is None:
            for row in range(nb):
                ref.extend(data[unit*row:unit*(row+1)])
                ref.extend(bytes(8))
        else:
            block=np.zeros((nb,272),np.uint8)
            block[:,:264]=np.frombuffer(data,np.uint8).reshape(nb,264)
            ref.extend(memoryview(block).cast('B'))
    if len(ref)!=nblocks*272: raise ValueError('B reference length mismatch')
    return encoder.packet(bytes(envelope[ref_size:ref_size+n]),w,h,q,key),bytes(ref)
