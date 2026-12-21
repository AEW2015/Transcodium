"""Exercise the Python ioctl layout against the C transport with a simulated PCIe BAR."""
from contextlib import ExitStack
import ctypes as c
import errno
from hashlib import sha256
import os
import stat
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from hawkeye import device, jobs, Busy, Cancelled
from run_driver import compiled


def packet(number):
    return struct.pack("<I",number) + bytes(60)


class TestBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manager = compiled(shared=True)
        lib = c.CDLL(str(manager.__enter__()))
        cls.addClassCleanup(manager.__exit__,None,None,None)
        lib.bridge_ioctl.argtypes = (c.c_uint, c.c_void_p, c.c_uint)
        cls.lib = lib

    def setUp(self):
        self.lib.bridge_reset()
        stack = ExitStack()
        self.addCleanup(stack.close)
        node = SimpleNamespace(st_mode=stat.S_IFCHR,st_rdev=17)
        for obj, opts in [
            (device.identity,dict(BASE_ID="1234567887654321"+"0"*48, SOF_SHA256="0"*64)),
            (device,dict(_node=lambda:17, status=self.status)),
            (device.os,dict(open=self.open_node,close=self.close_node,fstat=lambda fd:node)),
            (device.fcntl,dict(ioctl=self.ioctl)),
        ]:
            stack.enter_context(patch.multiple(obj,**opts))

    def status(self):
        return device.Status("ready","simulated",remaining=108000-self.lib.bridge_done(),
                             completed=self.lib.bridge_done(),expires=9999999999)

    def open_node(self, path, flags):
        self.assertEqual(path,device.DEVICE)
        self.assertTrue(flags & os.O_NONBLOCK)
        rc = self.lib.bridge_open()
        if rc < 0:
            raise OSError(-rc,os.strerror(-rc))
        return 98

    def close_node(self, fd):
        self.assertEqual(fd,98)
        self.assertEqual(self.lib.bridge_close(),0)

    def ioctl(self, fd, cmd, data=None):
        self.assertEqual(fd,98)
        buffer = None
        size = 0
        if data is not None:
            size = len(data)
            buf = c.c_ubyte * size
            buffer = buf.from_buffer(data) if isinstance(data,bytearray) else buf.from_buffer_copy(data)
        rc = self.lib.bridge_ioctl(cmd,buffer,size)
        if rc < 0:
            raise OSError(-rc,os.strerror(-rc))
        return rc

    def test_repeated_open_and_exclusion(self):
        for i in range(100):
            with device.Stream(6) as stream:
                self.assertEqual(stream.first,6*i)
                with self.assertRaises(Busy):
                    with device.Stream(1):
                        self.fail("second open")
                for j in range(6):
                    stream.queue(i*6+j,packet(j))
                for j in range(6):
                    with self.assertRaises(BlockingIOError):
                        stream.take(i*6+j)
                    data,stamp = stream.take(i*6+j)
                    self.assertEqual(data,packet(j)[:20])
                    self.assertGreater(stamp,0)
        self.assertEqual(self.lib.bridge_opens(),100)
        self.assertEqual(self.lib.bridge_done(),600)
        self.assertEqual(self.lib.bridge_activations(),1)
        self.assertFalse(self.lib.bridge_quarantined())

    def test_cancel_and_reopen(self):
        with self.assertRaises(Cancelled):
            with device.Stream(6) as stream:
                for i in range(6):
                    stream.queue(i,packet(i))
                raise Cancelled()
        with device.Stream(1) as stream:
            self.assertEqual(stream.first,6)
            with self.assertRaises(OSError) as problem:
                stream.queue(0,packet(0))
            self.assertEqual(problem.exception.errno,errno.EINVAL)
            stream.queue(6,packet(6))
            with self.assertRaises(BlockingIOError):
                stream.take(6)
            self.assertEqual(stream.take(6)[0],packet(6)[:20])
        self.assertFalse(self.lib.bridge_quarantined())

    def test_stitched_ledger(self):
        # The 2,835-picture reference cycle must restart at each 18,000-frame boundary.
        plan = SimpleNamespace(clip=SimpleNamespace(frames=18000),
            outputs=tuple(sha256(packet(i)[:20]).hexdigest() for i in range(2835)),
            packet=lambda src,i:packet(i%2835))
        with device.Stream(36000) as stream:
            jobs._capture(stream,plan,None,None,36000,jobs._Timer(None))
        self.assertEqual(self.lib.bridge_done(),36000)
        self.assertFalse(self.lib.bridge_quarantined())
