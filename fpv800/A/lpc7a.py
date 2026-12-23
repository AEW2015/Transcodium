"""Unsplit LPC7_FRAME adapter for 800 kb/s. Mismatched profiles fail closed."""
import struct
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from encode import packet
from board import SHAPES,FPS
try:
    import numpy as np
except ImportError:
    np=None

_FILL=memoryview(b'\x80'*3133440)
_ZERO=memoryview(bytes(524288))

def frame_id(index,w,h,fps=30):
    if index < 0 or index >= 1<<56: raise ValueError('index outside low 56 bits')
    return ((SHAPES.index((w,h)) | FPS.index(fps)<<3)<<56) | index

def geometry(fid):
    if not 0<=fid<1<<61 or ((fid>>56)&7)>=len(SHAPES):
        raise ValueError('unknown A profile')
    return SHAPES[(fid>>56)&7]

def pack(raw,w,h):
    if len(raw)!=w*h*3//2 or (w,h) not in SHAPES:
        raise ValueError('incorrect native I420 size')
    cols,rows=(w+63)//64,(h+63)//64
    if np is None:
        data=bytearray()
        for sy in range(rows):
            for sx in range(cols):
                for b in range(16):
                    x=sx*64+(b&1)*16+(b&4)*8
                    y=sy*64+(b&2)*8+(b&8)*4
                    for s,off in ((1,0),(2,w*h),(2,w*h*5//4)):
                        for j in range(y//s,(y+16)//s):
                            start=off+j*(w//s)
                            r=raw[start+x//s:start+min(x+16,w)//s] if j<h//s else b''
                            data.extend(bytes(r).ljust(16//s,b'\x80'))
        return bytes(data).ljust(3133440,b'\x80')
    dst=np.empty((rows*cols*16,384),dtype=np.uint8)
    for s,off,l in ((1,0,0),(2,w*h,256),(2,w*h*5//4,320)):
        plane=np.frombuffer(raw,np.uint8,count=w*h//s**2,offset=off).reshape(h//s,w//s)
        raster=np.empty((rows*64//s,cols*64//s),dtype=np.uint8)
        raster[h//s:,:]=128
        raster[:h//s,w//s:]=128
        raster[:h//s,:w//s]=plane
        side=16//s
        # [sby,sbx,qy,qx,by,bx,row,col] gives AV1's Morton traversal.
        blocks=raster.reshape(rows,2,2,side,cols,2,2,side).transpose(0,4,1,5,2,6,3,7)
        dst[:,l:l+side*side].reshape(blocks.shape)[:]=blocks
    return b''.join((dst,_FILL[dst.nbytes:]))

def parse(envelope,fid):
    w,h=geometry(fid)
    if len(envelope)!=524288: raise ValueError('wrong envelope size')
    magic,length,reserved=struct.unpack_from('<IIQ',envelope,524272)
    if magic!=0x37525043 or reserved or length<200 or length>524272 or (length-64)%136:
        raise ValueError('bad LPC7 trailer')
    if not envelope.startswith(_ZERO[:524272-length],length):
        raise ValueError('nonzero LPC7 padding')
    record_bytes=length-64
    frame,ticks,hz,flags,n,b,c,d,marker,size,reserved,profile,q=struct.unpack_from('<QQIIIIII4sIQII',envelope,record_bytes)
    if (frame,ticks,hz,flags,b,c,d,marker,size,reserved,profile,q)!=(fid,0,250000000,1,0,0,0,b'QPR8',64,0,0x41383030,160):
        raise ValueError('wrong A profile, frame ID or flags')
    if record_bytes!=136*((n+127)//128): raise ValueError('tile byte count mismatch')
    tile=bytearray()
    for off in range(0,record_bytes,136):
        if envelope[off:off+8]!=b'\x01'+bytes(7): raise ValueError('wrong lane tag')
        tile.extend(envelope[off+8:off+136])
    if any(tile[n:]): raise ValueError('nonzero tile padding')
    return packet(bytes(tile[:n]),w,h,q)
