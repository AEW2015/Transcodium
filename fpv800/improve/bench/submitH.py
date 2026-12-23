"""Synchronous C submit with private preallocated memory, same stock ioctl and packet validation."""
import ctypes as ct
import threading
from time import monotonic_ns
from C.bench.run import lpc7,fcntl,np,HostArea480,convert
from H import lpc7h as mod
from D.fast.pack import Tiler

class Direct:
    def __init__(self,w,h):
        self.w,self.h=w,h
        assert (w,h) in mod.SHAPES
        self.prep=HostArea480() if h==480 else None
        self.tiler=Tiler(w,h)
        self.output=ct.create_string_buffer(lpc7.ENVELOPE_BYTES)
        self.request=bytearray(lpc7.FRAME.size)
        self.owner=threading.get_ident()
        self.active=False

    def resize(self,raw):
        if self.active or self.owner!=threading.get_ident():raise RuntimeError('shared preparation context')
        if self.prep is None:return convert(raw,self.w,self.h)
        if not (isinstance(raw,np.ndarray) and raw.dtype==np.uint8 and raw.flags.c_contiguous and raw.nbytes==3110400):
            raise ValueError('expected contiguous camera I420 bytes')
        # The validated reader owns a complete independent array even after requeuing the V4L2 slot.
        self.prep.prepare(ct.cast(raw.ctypes.data,ct.c_char_p),self.prep.dest)
        return memoryview(self.prep.dest).cast('B').toreadonly()

    def submit(self,fd,native,fid):
        if self.active or threading.get_ident()!=self.owner:raise RuntimeError('cannot share synchronous C context')
        if mod.geometry(fid)!=(self.w,self.h):raise ValueError('profile mismatch')
        self.active=True
        try:
            payload=self.tiler.pack(native)
            if not isinstance(payload,ct.Array) or ct.sizeof(payload)!=lpc7.FRAME_BYTES:raise ValueError('invalid pack buffer')
            ip,op=ct.addressof(payload),ct.addressof(self.output)
            ct.memset(op,0,lpc7.ENVELOPE_BYTES)
            lpc7.FRAME.pack_into(self.request,0,ip,op,fid,0,0,0,0,0)
            start=monotonic_ns()
            fcntl.ioctl(fd,lpc7.LPC7_FRAME,self.request,True)
            stop=monotonic_ns()
            a,b,completed,dma,status,_,count,end=lpc7.FRAME.unpack(self.request)
            if (a,b,completed,status,count,end)!=(ip,op,fid,2,287744,lpc7.ENVELOPE_BYTES//4):
                raise ValueError('bad LPC7 completion')
            return lpc7.Upper(fid,dma,self.output.raw,start,stop,end)
        finally:self.active=False
