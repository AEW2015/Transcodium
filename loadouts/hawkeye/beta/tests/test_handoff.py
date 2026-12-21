from dataclasses import replace
import errno
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tools.handoff import Process, Snapshot, check_handoff

from hawkeye import device

class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.before = Snapshot("ready", "fixture", 0, 0, 0, False, True, True)
        self.busy = Snapshot("busy", "fixture", 1, 2, 1)
        self.stopped = Snapshot("ready", "fixture", 1, 2, 2, True, True, True)
        self.final = replace(self.stopped, opens=2, accepted=3, completed=3)
        self.contender = Process(2, 3, "busy")
        self.successor = Process(3, 0, "ok", True)

    def verify(self, mode, owner, **changes):
        args = dict(mode=mode, owner=owner, before=self.before, overlapping=self.busy,
                    stopped=self.stopped, final=self.final, contender=self.contender,
                    successor=self.successor)
        check_handoff(**(args | changes))

    def test_all_modes(self):
        for mode, code, result in (("normal", 0, "ok"), ("cancel", 130, "interrupted"),
                                   ("abrupt", -9, "signal")):
            with self.subTest(mode=mode):
                self.verify(mode, Process(1, code, result, mode=="normal"))

    def test_reject_unsafe_evidence(self):
        for changes, reason in (
            (dict(stopped=replace(self.stopped, owner_absent=False)), "unverified release"),
            (dict(stopped=replace(self.stopped, state="quarantined")), "unverified release"),
            (dict(stopped=replace(self.stopped, master_disabled=False)), "unverified release"),
            (dict(final=replace(self.final, session="other")), "session identity changed"),
            (dict(final=replace(self.final, opens=3)), "unexpected number"),
            (dict(stopped=replace(self.stopped, completed=1)), "unreconciled"),
            (dict(contender=replace(self.contender, result="permission")), "missing explicit Busy"),
            (dict(successor=replace(self.successor, pid=1)), "distinct process"),
            (dict(overlapping=replace(self.busy, completed=2)), "in-flight"),
            (dict(owner=Process(1, 1, "cleanup")), "operator review"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.verify("abrupt", **({"owner": Process(1, -9, "signal")} | changes))


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.open = Mock(return_value=11)
        self.close = Mock()
        node_stat = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=42)
        fake_os = SimpleNamespace(open=self.open, close=self.close, fstat=Mock(return_value=node_stat),
                                  O_CLOEXEC=1, O_RDWR=2, O_NONBLOCK=4, O_NOFOLLOW=8)
        self.ioctl = Mock(side_effect=self.ioctl_result)
        self.completed = 0
        self.status = Mock(return_value=device.Status("ready", "", remaining=20, expires=2**35))
        for name, value in dict(os=fake_os, fcntl=SimpleNamespace(ioctl=self.ioctl),
                                status=self.status, _node=lambda: 42,
                                identity=SimpleNamespace(BASE_ID="a"*64, SOF_SHA256="b"*64)).items():
            patcher = patch.object(device, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def ioctl_result(self, fd, command, data=None):
        self.assertEqual(fd, 11)
        if command in (device.PARK, device.CANCEL):
            return
        self.assertEqual(command, device.GET_INFO)
        device.INFO.pack_into(data, 0, 65536, device.SLOTS, device.MAX_INPUT, device.MAX_OUTPUT,
                              1, 101, self.completed, self.completed, 0, 30,
                              device.identity.BASE_ID.encode(), device.identity.SOF_SHA256.encode())

    def test_busy_snapshot_and_open_race(self):
        self.status.return_value = device.Status("busy", "")
        with self.assertRaises(device.Busy):
            device.Stream(1).__enter__()
        self.open.assert_not_called()
        self.status.return_value = device.Status("ready", "", remaining=20, expires=2**35)
        self.open.side_effect = OSError(errno.EBUSY, "busy")
        with self.assertRaises(device.Busy):
            device.Stream(1).__enter__()
        self.open.assert_called_once()
        self.close.assert_not_called()
        self.ioctl.assert_not_called()

    def test_clean_interrupt_and_ambiguous_cancel(self):
        with self.assertRaises(KeyboardInterrupt):
            with device.Stream(2):
                self.completed = 1
                raise KeyboardInterrupt
        self.assertEqual([call.args[1] for call in self.ioctl.call_args_list],
                         [device.GET_INFO, device.CANCEL, device.GET_INFO])
        self.close.assert_called_once_with(11)
        self.close.reset_mock()
        self.ioctl.reset_mock()

        def lost_ack(fd, command, data=None):
            if command == device.CANCEL:
                raise OSError(errno.EIO, "lost acknowledgment")
            self.ioctl_result(fd, command, data)

        self.ioctl.side_effect = lost_ack
        with self.assertRaises(device.HawkEyeError) as error:
            with device.Stream(2):
                raise KeyboardInterrupt
        self.assertEqual(error.exception.code, "cleanup")
        self.assertEqual([call.args[1] for call in self.ioctl.call_args_list],
                         [device.GET_INFO, device.CANCEL])
        self.close.assert_called_once_with(11)


if __name__ == "__main__":
    unittest.main(verbosity=2)
