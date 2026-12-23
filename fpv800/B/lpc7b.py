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
SHAPES=((640,360),(854,480))
FPS=(30,24,20,15)
def frame_id(index,w,h,fps=30):
    if not 0<=index<2**56: raise ValueError('frame index out of range')
    return (SHAPES.index((w,h)) + 8*FPS.index(fps))<<56 | index

def geometry(fid):
    if not 0<=fid<2**61 or ((fid>>56)&7)>=len(SHAPES): raise ValueError('invalid B profile')
    return SHAPES[(fid>>56)&7]

def pack(raw,w,h,previous_ref=None):
    if len(raw)!=w*h*3//2 or (w,h) not in SHAPES: raise ValueError('incorrect native input size')
    cols,rows=(w+63)//64,(h+63)//64
    n=cols*rows*16
    key=previous_ref is None
    if key: previous_ref=bytes(n*272)
    if len(previous_ref)!=n*272: raise ValueError('bad LAST reference size')
    header=struct.pack('<I',0x30425046+int(key))
    if np is None:
        dst=bytearray(header)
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
        return bytes(dst).ljust(3133440,b'\x80')
    # Adapt A's vectorized native block tiler. Keep all reference records opaque.
    data=bytearray(b'\x80')*3133440
    data[:4]=header
    dst=np.frombuffer(data,dtype=np.uint8,offset=4,count=n*656).reshape(n,656)
    for s,off,l in ((1,0,0),(2,w*h,256),(2,w*h*5//4,320)):
        plane=np.frombuffer(raw,np.uint8,count=w*h//s**2,offset=off).reshape(h//s,w//s)
        raster=np.full((rows*64//s,cols*64//s),128,dtype=np.uint8)
        raster[:h//s,:w//s]=plane
        side=16//s
        blocks=raster.reshape(rows,2,2,side,cols,2,2,side).transpose(0,4,1,5,2,6,3,7)
        dst[:,l:l+side*side]=blocks.reshape(-1,side*side)
    dst[:,384:]=np.frombuffer(previous_ref,np.uint8).reshape(n,272)
    return bytes(data)

def parse(envelope,fid):
    w,h=geometry(fid)
    if len(envelope)!=524288: raise ValueError('wrong B envelope size')
    magic,length,reserved=struct.unpack_from('<IIQ',envelope,524272)
    ref_size=((w+63)//64)*((h+63)//64)*16*272
    if magic!=0x37525043 or reserved or not ref_size+16<length<=524272:
        raise ValueError('bad LPC7 trailer')
    frame,n,key,q,profile=struct.unpack_from('<QHBBI',envelope,length-16)
    if frame!=fid or profile!=0x42383030 or q!=160 or key not in (0,1):
        raise ValueError('wrong B frame ID or profile')
    if not 0<n<=8192 or length!=ref_size+16+((n+7)//8)*8:
        raise ValueError('B tile length mismatch')
    if any(envelope[ref_size+n:length-16]) or bytes(envelope[length:524272]).strip(b'\0'):
        raise ValueError('B envelope padding')
    packet=encoder.packet(bytes(envelope[ref_size:ref_size+n]),w,h,q,key)
    return packet,bytes(envelope[:ref_size])
