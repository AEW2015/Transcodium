"""Synchronous LPC7_FRAME adapter with reusable output and request storage.

The caller opens the stock driver and controls session boundaries. The kernel
copies from the immutable input bytes and only writes the separate output
array and ioctl request structure. Never expose the scratch array to callers.
"""
import ctypes as ct
import fcntl
from threading import local
from time import monotonic_ns
from lpc7 import FRAME, FRAME_BYTES, ENVELOPE_BYTES, LPC7_FRAME, Upper, submit as _stock_submit

class _Scratch(local):
    def __init__(self):
        self.output=ct.create_string_buffer(ENVELOPE_BYTES)
        self.request=bytearray(FRAME.size)
        self.active=False

_scratch=_Scratch()

def submit(fd,tiled_i420,frame_id,*,split=True):
    """Mirror lpc7.submit. Retain the stock path for split or reentrant use."""
    if split or _scratch.active:
        return _stock_submit(fd,tiled_i420,frame_id,split=split)
    if type(tiled_i420) is not bytes or len(tiled_i420)!=FRAME_BYTES:
        raise ValueError('expected an exact-length immutable LPC7 input')
    # The pointer's lifetime includes the complete synchronous ioctl. Embedded
    # zeroes are legal. Only the driver's fixed-length copy_from_user reads it.
    source=ct.c_char_p(tiled_i420)
    address=ct.cast(source,ct.c_void_p).value
    dest=_scratch.output
    request=_scratch.request
    _scratch.active=True
    try:
        ct.memset(ct.addressof(dest),0,ENVELOPE_BYTES)
        FRAME.pack_into(request,0,address,ct.addressof(dest),frame_id,0,0,0,0,0)
        start=monotonic_ns()
        fcntl.ioctl(fd,LPC7_FRAME,request,True)
        stop=monotonic_ns()
        inp,out,done,dma_ns,status,_,h2c,c2h=FRAME.unpack(request)
        if (done!=frame_id or status!=2 or h2c!=FRAME_BYTES//4 or c2h!=ENVELOPE_BYTES//4
                or inp!=address or out!=ct.addressof(dest)):
            raise ValueError('invalid LPC7_FRAME completion')
        return Upper(done,dma_ns,dest.raw,start,stop,c2h)
    finally:
        _scratch.active=False
