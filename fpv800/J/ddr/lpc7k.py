"""LPDDR4 LAST LPC7 adapter. Select a key on startup and after any discontinuity."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import struct

try:
    import numpy as np
except ImportError:
    np=None

# Reuse only B's AV1 OBU syntax. No host reference array or block updates.
_spec=spec_from_file_location("d_packet_encoder",next(r/"B/encode.py" for r in Path(__file__).resolve().parents if (r/"B/encode.py").is_file()))
_encoder=module_from_spec(_spec)
_spec.loader.exec_module(_encoder)
SHAPES=((640,360),(854,480),(960,540),(1280,720),(1920,1080))
FPS=(30,24,20,15)
KEY=1<<61
H2C=3133440
C2H=524288
PAD_WORDS=64
STRIDE=384+4*PAD_WORDS
PREFIX_WORDS=61440
PREFIX=8*PREFIX_WORDS
_FILL=memoryview(b"\x80"*H2C)
_ZERO=memoryview(bytes(C2H))


def frame_id(index,w,h,fps=30,key=True):
    if not isinstance(index,int) or not 0<=index<1<<56:
        raise ValueError("index outside low 56 bits")
    if key not in (True,False):
        raise ValueError("expected binary key flag")
    if h>=540 and fps!=30: raise ValueError("K supports 540p and up at 30 fps")
    return index | ((SHAPES.index((w,h)) | FPS.index(fps)<<3)<<56) | (KEY if key else 0)


def geometry(fid):
    if not isinstance(fid,int) or not 0<=fid<1<<62 or ((fid>>56)&7)>=len(SHAPES):
        raise ValueError("unsupported profile")
    if ((fid>>56)&7)>=2 and ((fid>>59)&3): raise ValueError("K supports 540p and up at 30 fps")
    return SHAPES[(fid>>56)&7]


def pack(raw,w,h):
    """Native Morton-order I420. 1080p has no transport padding."""
    src=memoryview(raw).cast("B")
    if (w,h) not in SHAPES or len(src)!=w*h*3//2:
        raise ValueError("invalid native I420 input")
    stride=384 if h==1080 else STRIDE
    rows,cols=(h+63)//64,(w+63)//64
    planes=((1,0,0),(2,w*h,256),(2,w*h*5//4,320))
    if np is None:
        tiled=bytearray(_FILL)
        offset=0
        for y in range(0,h,64):
            for x in range(0,w,64):
                for b in range(16):
                    bx=x+(b&1)*16+(b&4)*8
                    by=y+(b&2)*8+(b&8)*4
                    for s,base,p in planes:
                        length=max(0,min(16,w-bx)//s)
                        for j in range(max(0,min(16,h-by)//s)):
                            start=base+(by//s+j)*(w//s)+bx//s
                            dest=offset+p+j*16//s
                            tiled[dest:dest+length]=src[start:start+length]
                    offset+=stride
        return bytes(tiled)
    tiled=np.empty((rows*cols*16,stride),np.uint8)
    tiled[:,384:]=128
    for s,base,p in planes:
        side=16//s
        plane=np.full((rows*64//s,cols*64//s),128,np.uint8)
        plane[:h//s,:w//s]=np.frombuffer(src,np.uint8,w*h//(s*s),base).reshape(h//s,w//s)
        blocks=plane.reshape(rows,2,2,side,cols,2,2,side).transpose(0,4,1,5,2,6,3,7)
        tiled[:,p:p+side*side].reshape(blocks.shape)[:]=blocks
    return b"".join((tiled,_FILL[tiled.nbytes:]))


def parse_checked(envelope,fid):
    """Check identity, configuration, key flag and all padding before OBU wrapping."""
    w,h=geometry(fid)
    key=bool(fid&KEY)
    if len(envelope)!=C2H:
        raise ValueError("bad LPC7 frame length")
    magic,n,reserved=struct.unpack_from("<IIQ",envelope,C2H-16)
    if magic!=0x37525043 or reserved or not PREFIX+40<=n<=PREFIX+8224 or n%8:
        raise ValueError("bad LPC7 trailer")
    frame,size,flags,q,profile=struct.unpack_from("<QHBBI",envelope,n-16)
    if (frame,flags,q,profile)!=(fid,int(key),160,0x43383030):
        raise ValueError("wrong frame ID, key flag, Q or profile")
    if not 1<=size<=8192 or n-PREFIX-32!=(size+7)//8*8:
        raise ValueError("bad tile length")
    if (not envelope.startswith(_ZERO[:PREFIX]) or any(envelope[PREFIX+size:n-32])
            or not envelope.startswith(_ZERO[:C2H-16-n],n)):
        raise ValueError("nonzero LPC7 padding")
    check=int.from_bytes(envelope[n-32:n-16],"little")
    return _encoder.packet(bytes(envelope[PREFIX:PREFIX+size]),w,h,q,key),f"{check:032x}"


def parse(envelope,fid):
    return parse_checked(envelope,fid)[0]
