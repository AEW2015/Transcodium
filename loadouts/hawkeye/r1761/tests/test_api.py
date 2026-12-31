"""Pure host-side tests. No real device node, drivers or Farm access."""
import contextlib
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import hawkeye as hk
from hawkeye import cli, jobs, clips


def digest(data):
    return sha256(data).hexdigest()


class Replay:
    def __init__(self, count):
        self.first = 83
        self.count = count
        self.accepted = self.retired = 0
        self.peak = 0
        self.closed = False
        self.bad_time = self.bad_output = self.bad_close = False
        self.backpressure = True

    def __enter__(self):
        return self

    def __exit__(self, typ, exc, tb):
        self.closed = True
        if self.bad_close:
            raise hk.HawkEyeError("ledger", "park failed")
        if typ is None:
            assert self.accepted == self.retired == self.count

    def queue(self, index, data):
        if self.backpressure:
            self.backpressure = False
            raise BlockingIOError()
        assert self.first + self.accepted == index
        assert data == bytes([self.accepted % 7])
        self.accepted += 1
        self.peak = max(self.peak, self.accepted - self.retired)
        assert self.peak <= 6

    def take(self, index):
        assert self.first + self.retired == index
        if self.accepted < self.count and self.accepted - self.retired < 6:
            raise BlockingIOError()
        data = bytes([self.retired % 7])
        self.retired += 1
        return (b"corrupt" if self.bad_output else data, 0 if self.bad_time else self.retired)


class Jobs(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)
        self.out = self.folder/"test.mp4"
        self.source = self.folder/"clip.mov"
        self.source.write_bytes(bytes(range(7)))
        self.plan = clips._Plan(hk.Clip(str(self.source),"camera",7,30,7/30,1,False),
            SimpleNamespace(packets=tuple(range(7))),clips._identity(self.source.stat()),
            tuple(digest(bytes([i])) for i in range(7)), tuple(digest(bytes([i])) for i in range(7)),
            dict(annex_b_sha256=digest(bytes(range(7))),output_sha256=digest(b"mp4"),audio_offsets=[1]))
        self.device = Replay(7)
        self.ready = hk.Status("ready","OK",remaining=108000,expires=9999999999)

        def mux(a,b,elem,source,out,index):
            assert self.device.closed
            out.write_bytes(b"mp4")
            return [1]

        def read(s,i):
            s.seek(i)
            return s.read(1)

        mocks = [patch.object(jobs,"Stream",return_value=self.device),
                 patch.object(jobs,"status",return_value=self.ready),
                 patch.object(clips,"_prepare",return_value=self.plan),
                 patch.object(jobs._media,"mux",side_effect=mux),
                 patch.object(jobs._media,"load_packet",side_effect=read)]
        self.open, self.status, self.prepare, self.mux, self.reader = [m.start() for m in mocks]
        for m in mocks:
            self.addCleanup(m.stop)

    def fails(self, code, **opts):
        with self.assertRaises(hk.HawkEyeError) as ctx:
            hk.encode(self.source,self.out,**opts)
        self.assertEqual(ctx.exception.code, code)
        self.assertFalse(any(self.folder.glob(".hawkeye-*")))

    def test_output_and_progress(self):
        events = []
        r = hk.encode(self.source,self.out,progress=events.append)
        self.assertEqual((r.frames,r.first_sequence,r.next_sequence),(7,83,90))
        self.assertEqual(r.mp4_sha256,digest(self.out.read_bytes()))
        self.assertEqual(self.device.peak,6)
        self.assertEqual([p.stage for p in events],["check","encode","encode","close","verify"])
        self.assertEqual(events[-1].fraction,1)
        self.assertIn("host",str(events[-1]))
        self.assertGreater(r.encode_fps,0)

    def test_repeats_without_files(self):
        self.device.count = 42
        r = hk.load(6)
        self.assertEqual((r.frames,r.next_sequence,r.output),(42,125,None))
        self.open.assert_called_once_with(42)
        self.mux.assert_not_called()
        self.assertEqual(list(self.folder.iterdir()),[self.source])

    def test_repeat_bounds(self):
        for repeat in (True,-1,0,1.0,7,"1"):
            with self.assertRaises(hk.HawkEyeError):
                hk.load(repeat)
        self.open.assert_not_called()

    def test_busy_short_circuits(self):
        self.status.return_value = hk.Status("busy","")
        self.fails("busy")
        self.open.assert_not_called()
        self.prepare.assert_not_called()

    def test_cancel(self):
        self.fails("cancelled", progress=lambda p: p.stage != "close")
        self.assertTrue(self.device.closed)
        self.assertFalse(self.out.exists())
        self.mux.assert_not_called()

    def test_interrupt(self):
        self.device.take = lambda i: (_ for _ in ()).throw(KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            hk.encode(self.source,self.out)
        self.assertTrue(self.device.closed)
        self.assertFalse(self.out.exists())

    def test_failed_close(self):
        self.device.bad_close = True
        self.fails("ledger")
        self.mux.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_corrupt_frame(self):
        self.device.bad_output = True
        self.fails("mismatch")
        self.assertTrue(self.device.closed)
        self.assertFalse(self.out.exists())

    def test_wrong_timestamp(self):
        self.device.bad_time = True
        self.fails("ledger")

    def test_audio_offset_mismatch(self):
        self.mux.side_effect = lambda a,b,c,d,out,f: (out.write_bytes(b"mp4"),[2])[1]
        self.fails("mismatch")
        self.assertFalse(self.out.exists())

    def test_overwrite_and_symlink(self):
        self.out.symlink_to(self.folder/"missing")
        self.fails("exists")
        self.open.assert_not_called()

    def test_publish_race(self):
        def race(*args):
            self.out.write_bytes(b"existing")
            args[4].write_bytes(b"mp4")
            return [1]
        self.mux.side_effect = race
        self.fails("exists")
        self.assertEqual(self.out.read_bytes(),b"existing")

    def test_file_mutation(self):
        self.source.write_bytes(b"changed!")
        self.fails("input")
        self.open.assert_not_called()

    def test_stall(self):
        self.device.queue = lambda *args: (_ for _ in ()).throw(BlockingIOError())
        with patch.object(jobs, "monotonic", side_effect=range(0,100,5)):
            self.fails("timeout")
        self.assertTrue(self.device.closed)

    def test_json_result(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["encode","camera",str(self.out),"--json"]),0)
        self.assertEqual(json.loads(out.getvalue())["frames"],7)

    def test_json_error(self):
        out = io.StringIO()
        self.status.return_value = hk.Status("busy","")
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["load","--json"]),3)
        self.assertEqual(json.loads(out.getvalue())["error"],"busy")


class PreflightProgress(unittest.TestCase):
    def test_reading_reports_input_only(self):
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"source.mov"
            path.write_bytes(bytes(1777))
            h = clips.digest(path, jobs._Timer(events.append).reading)
            self.assertEqual(h, digest(path.read_bytes()))
        self.assertEqual(events[-1].stage,"check")
        self.assertEqual(events[-1].input_fraction,1)
        self.assertEqual(events[-1].completed,0)
        self.assertIn("100% checked",str(events[-1]))

    def test_cancel_preflight(self):
        with self.assertRaises(hk.Cancelled):
            hk.check(progress=lambda event:False)

    def test_reject_load_before_reading_gigabytes(self):
        ready = hk.Status("ready","ok",remaining=107999,expires=9999999999)
        with patch.object(jobs,"status",return_value=ready), patch.object(clips,"_prepare") as prepare:
            with self.assertRaisesRegex(hk.HawkEyeError,"remaining"):
                hk.load(6)
            prepare.assert_not_called()
