"""No USB, JTAG or Quartus access. Simulate every loader and cable call."""
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import v11d_svf as tool


TAP = "index 0:\n  idcode 0x2e240dd\n  type HawkEye\n  irlength 10\n"
PAYLOAD = b"test data"


class V11dSVF(unittest.TestCase):
    def setUp(self):
        for name, value in (("SVF_SHA256", sha256(PAYLOAD).hexdigest()),
                            ("SOF_SHA256", sha256(b"sof").hexdigest())):
            self.replace(name, value)
        self.cable = self.replace("cable")
        self.cable.return_value = ("A", "1")
        self.run = patch.object(subprocess, "run")
        self.process = self.run.start()
        self.addCleanup(self.run.stop)
        output = patch("builtins.print")
        output.start()
        self.addCleanup(output.stop)

    def replace(self, name, *args):
        context = patch.object(tool, name, *args)
        self.addCleanup(context.stop)
        return context.start()

    @staticmethod
    def result(text, code=0):
        return subprocess.CompletedProcess(["openFPGALoader"], code, stdout=text)

    def test_check_is_offline(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / tool.SVF_NAME
            path.write_bytes(PAYLOAD)
            with patch("sys.argv", ["tool", str(path)]):
                self.assertEqual(tool.main(), 0)
        self.process.assert_not_called()
        self.cable.assert_not_called()

    def test_bad_image_before_detection(self):
        with self.assertRaises(ValueError):
            tool.program(PAYLOAD + b"wrong")
        self.cable.assert_not_called()
        self.process.assert_not_called()

    def test_exact_chain_and_ir_required(self):
        for response in ("", TAP * 2, TAP.replace("index 0", "index 1"),
                         TAP.replace("dd", "dc"), TAP.replace("length 10", "length 8")):
            with self.subTest(response=response), self.assertRaises(ValueError):
                tool.check_tap(response)

    def test_cable_change_stops_before_playback(self):
        self.cable.side_effect = [("A", "1"), ("A", "2")]
        self.process.return_value = self.result(TAP)
        with self.assertRaises(ValueError):
            tool.program(PAYLOAD)
        self.assertEqual(self.process.call_count, 1)

    def test_one_checked_sram_playback(self):
        def simulate(command, **kwargs):
            self.assertEqual(command[:5], ["openFPGALoader", "-c", "usb-blaster",
                                           "--misc-device", "02e240dd,10,HawkEye"])
            if command[5:] == ["--detect"]:
                return self.result(TAP)
            self.assertEqual(command[5:-1], ["--index-chain", "0"])
            self.assertEqual(Path(command[-1]).read_bytes(), PAYLOAD)
            return self.result("end of SVF file\n")
        self.process.side_effect = simulate
        tool.program(PAYLOAD)
        self.assertEqual(self.process.call_count, 2)

    def test_no_retry_on_error_or_missing_completion(self):
        for failure in (self.result("OK"), self.result("end of SVF file", 1),
                        self.result("USB error\nend of SVF file"), self.result("timeout")):
            self.process.reset_mock()
            self.process.side_effect = [self.result(TAP), failure]
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                tool.program(PAYLOAD)
            self.assertEqual(self.process.call_count, 2)

    def test_conversion_keeps_payload_and_rejects_extra_commands(self):
        before = b"!Device #1: 10AX048E4 - original.sof date\nSTATE IDLE;\nSDR 4 TDI (A);\n"
        expected = (b"!Device #1: 10AX048E4\n" + tool.ID_CHECK +
                    b"STATE IDLE;\nSDR 4 TDI (A);\n" + tool.TAP_RESET)
        self.replace("SVF_SHA256", sha256(expected).hexdigest())
        self.assertEqual(tool.guard(before), expected)
        with self.assertRaises(ValueError):
            tool.guard(before + b"SIR 10 TDI (003);\n")

    def test_wrong_sof_never_converted(self):
        with TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.sof"
            bad.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                tool.convert(bad, Path(tmp) / "output.svf")
        self.process.assert_not_called()
