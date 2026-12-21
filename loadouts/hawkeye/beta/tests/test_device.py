import errno
import os
from pathlib import Path
import stat
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from hawkeye import device as dev
from hawkeye.errors import HawkEyeError, Busy

BASE = "ab"*32
SOF = "df"*32
ID = "34"*20
NODE = SimpleNamespace(st_mode=stat.S_IFCHR | 0o600, st_rdev=os.makedev(10,90))


def report(**updates):
    values = dict(state="ready", abi=1, boot="01f408fb", token=BASE[:16], flags=0,
                  occupied=0, drain="1f", head=0, arm="41524d01", accepted=0, completed=0,
                  opens=0, limit=108000, expires=9999999999, image=BASE, sof=SOF)
    return " ".join(f"{k}={v}" for k,v in {**values,**updates}.items())


def stub(port, vendor, product, command):
    port.mkdir(parents=True)
    (port/"vendor").write_text(hex(vendor))
    (port/"device").write_text(hex(product))
    (port/"config").write_bytes(struct.pack("<HHH",vendor,product,command))


class Transport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.pci = root/"pci"
        self.top = root/dev.ROOT
        self.endpoint = self.top/dev.BDF
        self.pci.mkdir()
        stub(self.top,0x8086,0x1905,2)
        stub(self.endpoint,0x1172,0xa149,2)
        with (self.endpoint/"config").open("ab") as f:
            f.write(bytes(10)+struct.pack("<I",0x80000000))
        for port in [self.top,self.endpoint]:
            (self.pci/port.name).symlink_to(port)
        for prefix in ("current","max"):
            (self.endpoint/(prefix+"_link_width")).write_text("1")
            (self.endpoint/(prefix+"_link_speed")).write_text("8.0 GT/s PCIe")
        (self.endpoint/"resource").write_text("0x80000000 0x80000fff 0x200")
        (self.endpoint/"resource0").write_bytes(bytes(4096))
        self.module = root/"module"
        (self.module/"notes").mkdir(parents=True)
        (self.module/"notes/.note.gnu.build-id").write_bytes(struct.pack("=3I4s",4,20,3,b"GNU\0")+bytes.fromhex(ID))
        (self.module/"parameters").mkdir()
        self.words = self.module/"parameters/status"
        self.words.write_text(report())
        (root/"driver").mkdir()
        (root/"driver/module").symlink_to(self.module)
        (self.endpoint/"driver").symlink_to(root/"driver")
        (root/"dev").write_text("10:90")
        self.device = root/"mock-hawkeye0"
        self.device.touch()
        self.patch(patch.multiple(dev,PCI=self.pci,DEVICE=self.device,MISC=root,MODULE=self.module))
        self.patch(patch.multiple(dev.identity,BUILD_ID=ID,KERNEL=os.uname().release,
                                  BASE_ID=BASE,SOF_SHA256=SOF))
        real = Path.lstat
        self.patch(patch.object(Path,"lstat",lambda p: NODE if p == self.device else real(p)))

    def patch(self,p):
        self.addCleanup(p.stop)
        return p.start()

    def test_first_open(self):
        with patch.object(dev.os,"open",side_effect=AssertionError("status must never open a node")):
            s = dev.status().check(135)
        self.assertTrue(s.ready)
        self.assertEqual(s.boot_ms,500)

    def test_reusable(self):
        self.words.write_text(report(state="idle",arm="41524d56",drain="1e",accepted=40,completed=40,opens=1))
        s = dev.status()
        self.assertTrue(s.ready)
        self.assertEqual(s.remaining,107960)
        with self.assertRaisesRegex(HawkEyeError,"remaining"):
            s.check(108000)

    def test_states(self):
        for key, changes in [
            ("incompatible",dict(abi=2)), ("incompatible",dict(sof="ff"*32)),
            ("incompatible",dict(token="0"*16)), ("startup_failed",dict(boot="01f408f0")),
            ("startup_failed",dict(boot="000108fb")), ("startup_failed",dict(completed=1)),
            ("fault",dict(flags="f")), ("fault",dict(arm="41524d09")),
            ("unsafe",dict(occupied=1)), ("unsafe",dict(arm="41524d26")),
            ("busy",dict(state="busy",flags=1)), ("expired",dict(expires=1)),
            ("unsafe",dict(expires=1,occupied=1))]:
            with self.subTest(changes=changes):
                self.words.write_text(report(**changes))
                self.assertEqual(dev.status().state,key)
        self.words.write_text("state=quarantined")
        self.assertEqual(dev.status().state,"quarantined")
        self.words.write_text("state=ready")
        self.assertFalse(dev.status().ready)

    def test_hard_stop_before_driver_read(self):
        forbidden = dev._state
        with patch.object(dev,"_state",side_effect=AssertionError("stale status must stop")):
            for port in (self.endpoint,self.top):
                config = port/"config"
                original = config.read_bytes()
                config.write_bytes(b"\xff"*6)
                self.assertEqual(dev.status().state,"stale")
                config.write_bytes(original)
        self.assertIs(dev._state,forbidden)

    def test_stale_allocation_blocks_status_before_mmio(self):
        config = self.endpoint/"config"
        header = config.read_bytes()[:16]
        with patch.object(dev,"_state",side_effect=AssertionError("must stop before driver status")):
            for bar in [0,0x80001000,0x80000004,0xffffffff,None]:
                config.write_bytes(header+(struct.pack("<I",bar) if bar is not None else b""))
                self.assertEqual(dev.status().state,"bar")

    def test_changed_node(self):
        (dev.MISC/"dev").write_text("10:91")
        self.assertEqual(dev.status().state,"driver")

    def test_slot_checks(self):
        (self.endpoint/"max_link_width").write_text("8")
        self.assertEqual(dev.status().state,"link")
        (self.endpoint/"max_link_width").write_text("1")
        (self.endpoint/"resource0").write_bytes(bytes(512))
        self.assertEqual(dev.status().state,"bar")
        (self.top/"0000:02:00.1").mkdir()
        self.assertEqual(dev.status().state,"topology")

    def test_busy_after_check(self):
        with patch.object(dev.os,"open",side_effect=OSError(errno.EBUSY,"busy")):
            with self.assertRaises(Busy):
                with dev.Stream(10):
                    self.fail()

    def test_opened_node_must_verify_before_ioctl(self):
        mismatch = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=os.makedev(10, 91))
        for result in (dict(return_value=mismatch), dict(side_effect=OSError(errno.EIO, "fstat failed"))):
            with self.subTest(result=result):
                stream = dev.Stream(1)
                with patch.object(dev.os, "open", return_value=1234), \
                     patch.object(dev.os, "fstat", **result), patch.object(dev.os, "close") as close, \
                     patch.object(dev.fcntl, "ioctl") as ioctl:
                    with self.assertRaisesRegex(HawkEyeError, "Stop and contact the operator") as problem:
                        with stream:
                            self.fail("unverified stream admitted")
                    self.assertEqual(problem.exception.code, "cleanup")
                    self.assertIsNotNone(problem.exception.__cause__)
                    self.assertIsNone(stream.fd)
                    close.assert_called_once_with(1234)
                    ioctl.assert_not_called()

    def test_initial_info_and_close_errors_preserve_primary_cause(self):
        stream = dev.Stream(1)
        primary = OSError(errno.EBUSY, "initial info failed")
        close_error = OSError(errno.EINTR, "close interrupted")
        with patch.object(dev.os, "open", return_value=1234), \
             patch.object(dev.os, "fstat", return_value=NODE), \
             patch.object(dev.os, "close", side_effect=close_error) as close, \
             patch.object(dev.fcntl, "ioctl", side_effect=primary) as ioctl:
            with self.assertRaisesRegex(HawkEyeError, "initial info failed.*close interrupted") as problem:
                with stream:
                    self.fail("unverified stream admitted")
            self.assertEqual(problem.exception.code, "cleanup")
            self.assertIs(problem.exception.__cause__, primary)
            self.assertIsNone(stream.fd)
            close.assert_called_once_with(1234)
            ioctl.assert_called_once()
            self.assertEqual(ioctl.call_args.args[:2], (1234, dev.GET_INFO))

    def test_close_error_after_successful_park(self):
        stream = dev.Stream(1)
        stream.first, stream.fd = 7, 1234
        failure = OSError(errno.EINTR, "close interrupted")
        with patch.object(stream, "wait_idle"), patch.object(stream, "info", return_value=8), \
             patch.object(dev.os, "close", side_effect=failure) as close, \
             patch.object(dev.fcntl, "ioctl") as ioctl:
            with self.assertRaisesRegex(HawkEyeError, "close interrupted.*contact the operator") as problem:
                stream.__exit__(None, None, None)
            self.assertEqual(problem.exception.code, "cleanup")
            self.assertIs(problem.exception.__cause__, failure)
            self.assertIsNone(stream.fd)
            ioctl.assert_called_once_with(1234, dev.PARK)
            close.assert_called_once_with(1234)

    def test_time_budget(self):
        s = dev.Status("ready","",remaining=108000,expires=200)
        with patch.object(dev.time,"time",return_value=100):
            self.assertTrue(s.check(135).ready)
            with self.assertRaisesRegex(HawkEyeError,"little time"):
                s.check(18000)

    def test_close_waits_and_parks(self):
        ops = []
        states = iter([(91,30),(92,2),(92,30),(92,30)])
        def ioctl(fd,cmd,data=None):
            ops.append(cmd)
            if cmd == dev.GET_INFO:
                n,drain = next(states)
                dev.INFO.pack_into(data,0,65536,6,dev.MAX_INPUT,dev.MAX_OUTPUT,1,101,n,n,0,drain,
                                   BASE.encode(),SOF.encode())
        with patch.object(dev.os,"open",return_value=1234), patch.object(dev.os,"fstat",return_value=NODE), \
             patch.object(dev.os,"close") as close, patch.object(dev.fcntl,"ioctl",side_effect=ioctl):
            with dev.Stream(1) as stream:
                self.assertEqual(stream.first,91)
            close.assert_called_once_with(1234)
        self.assertEqual(ops,[dev.GET_INFO]*3+[dev.PARK,dev.GET_INFO])

    def test_wrong_completion_cookie(self):
        def ioctl(fd,cmd,buf):
            address,_,i,_,_,_ = dev.BUFFER.unpack(buf)
            dev.BUFFER.pack_into(buf,0,address,1,i,5,i,0)
        with patch.object(dev.fcntl,"ioctl",side_effect=ioctl):
            with self.assertRaisesRegex(HawkEyeError,"completion"):
                dev.Stream(1).take(91)

    def test_cancel_verifies_retirement(self):
        ops = []
        def ioctl(fd,cmd,data=None):
            ops.append(cmd)
            if cmd == dev.GET_INFO:
                n = 0 if len(ops)==1 else 2
                dev.INFO.pack_into(data,0,65536,6,dev.MAX_INPUT,dev.MAX_OUTPUT,1,101,n,n,0,30,
                                   BASE.encode(),SOF.encode())
        with patch.object(dev.os,"open",return_value=1234), patch.object(dev.os,"fstat",return_value=NODE), \
             patch.object(dev.os,"close") as close, patch.object(dev.fcntl,"ioctl",side_effect=ioctl):
            with self.assertRaises(KeyboardInterrupt):
                with dev.Stream(4):
                    raise KeyboardInterrupt()
            close.assert_called_once_with(1234)
        self.assertEqual(ops,[dev.GET_INFO,dev.CANCEL,dev.GET_INFO])

    def test_cancel_quarantine_is_visible(self):
        stream = dev.Stream(2)
        stream.fd = 1234
        with patch.object(dev.os,"close") as close, patch.object(dev.fcntl,"ioctl",side_effect=OSError(errno.EIO,"fault")):
            with self.assertRaises(HawkEyeError) as problem:
                stream.__exit__(KeyboardInterrupt,KeyboardInterrupt(),None)
            close.assert_called_once_with(1234)
            self.assertEqual(problem.exception.code,"cleanup")

    def test_ambiguous_park_is_not_replayed(self):
        for failure in (OSError(errno.EIO,"fault"), KeyboardInterrupt()):
            stream = dev.Stream(3)
            stream.first,stream.fd = 7,1234
            with patch.object(stream,"wait_idle"), patch.object(dev.os,"close") as close, \
                 patch.object(dev.fcntl,"ioctl",side_effect=failure) as ioctl:
                with self.assertRaises(HawkEyeError) as error:
                    stream.__exit__(None,None,None)
                self.assertEqual(error.exception.code,"cleanup")
                ioctl.assert_called_once_with(1234,dev.PARK)
                close.assert_called_once_with(1234)
