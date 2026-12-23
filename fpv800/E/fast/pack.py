"""Reusable C native I420 tiling. The caller controls synchronous submission."""
import ctypes as ct
from pathlib import Path

H2C=3133440
LIBRARY=Path(__file__).resolve().with_name("build")/"tiler.so"


class Tiler:
    """One fixed size and one buffer per single consumer.

    pack() borrows its input only for the call. Its result aliases private
    mutable storage until the next call. Do not modify the output or run
    pack() again until the consumer's synchronous copy has returned.
    """
    __slots__=("_buf","_address","_native","_tile")

    def __init__(self,w,h):
        if (w,h) not in ((640, 360), (854, 480), (960, 540), (1280, 720), (1920, 1080)):
            raise ValueError("unsupported geometry")
        self._native=w*h*3//2
        self._buf=ct.create_string_buffer(H2C)
        self._address=ct.addressof(self._buf)
        ct.memset(self._address,128,H2C)
        lib=ct.CDLL(str(LIBRARY))
        self._tile=getattr(lib,'tile'+str(h))
        self._tile.argtypes=[ct.c_void_p,ct.c_void_p]
        self._tile.restype=None

    def pack(self,native):
        if type(native) is bytes:
            if len(native)!=self._native:
                raise ValueError("wrong native I420 size")
            # ctypes keeps the immutable bytes alive across the call.
            self._tile(native,self._address)
        else:
            view=memoryview(native).cast("B")
            if len(view)!=self._native:
                raise ValueError("wrong native I420 size")
            if view.readonly:
                # NumPy's view gives a pointer into sliced read-only storage.
                # No intermediate copy or materialized plane is needed.
                import numpy as np
                source=np.frombuffer(view,dtype=np.uint8)
                address=source.ctypes.data
            else:
                address=ct.addressof(ct.c_ubyte.from_buffer(view))
            if address<self._address+H2C and self._address<address+self._native:
                raise ValueError("input aliases the LPC7 destination")
            self._tile(address,self._address)
        return self._buf
