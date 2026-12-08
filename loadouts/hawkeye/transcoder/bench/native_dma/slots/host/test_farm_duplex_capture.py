#!/usr/bin/env python3
"""Exercise farm profile decisions with a mock endpoint and the real cleanup helper."""

from contextlib import redirect_stderr
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import farm_duplex_capture as duplex
from generate_farm_duplex_install import generate
from paced_two_slot_trace import verified_farm_receipt

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import farm_payload_smoke


BDF = duplex.BDF
START = f"5,100,0,-;hawkeye_native_diag {BDF}: HAWKEYE_NATIVE_BEGIN gen=3"
PASS = f"5,101,0,-;hawkeye_native_diag {BDF}: HAWKEYE_NATIVE_PACED_DUPLEX_PASS sequence_count=96 capture_bytes=177"
FINISH = f"5,102,0,-;hawkeye_native_diag {BDF}: HAWKEYE_NATIVE_FINISH result=0 quarantined=0"
BAD_TERMINAL = FINISH.replace("result=0", "result=-84")
QUARANTINE = f"3,102,0,-;hawkeye_native_diag {BDF}: HAWKEYE_NATIVE_QUARANTINE rc=-110"
SOF = "a" * 64


class ProfileTest(unittest.TestCase):
    def test_configured_read_request_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            device = Path(directory)
            registers = bytearray(256)
            registers[6] = 0x10
            registers[0x34] = 0x40
            registers[0x41] = 0x70
            registers[0x70] = 0x10
            registers[0x79] = 0x20
            (device / "config").write_bytes(registers)
            self.assertEqual(duplex.verify_read_request_size(device, 256), 512)
            registers[0x79] = 0
            (device / "config").write_bytes(registers)
            with self.assertRaisesRegex(RuntimeError, "128 bytes, needs 256"):
                duplex.verify_read_request_size(device, 256)
            registers[0x70] = 1
            registers[0x71] = 0x40
            (device / "config").write_bytes(registers)
            with self.assertRaisesRegex(RuntimeError, "no device control register"):
                duplex.verify_read_request_size(device, 256)

    def run_wrapper(self, records, capture=b"mock capture", insertion_status=0, note_matches=True):
        board = Mock()
        board.topology.return_value = (object(), object())
        board.snapshot.return_value = {"command": 0, "enable_count": 0, "bar0_config": 0, "bar0_start": 4096}
        board.log.side_effect = lambda marker, data: print(marker, json.dumps(data, sort_keys=True))
        pace = Mock()
        pace.expected_capture_bytes.return_value = 177
        state = Mock()
        state.exists.return_value = False
        payload = SimpleNamespace(MODULE_STATE=state, verify_bar=Mock(), kernel_receipt=Mock(return_value=records),
                                  finish_transport=farm_payload_smoke.finish_transport)
        calls = []

        def command(args, **options):
            calls.append(args)
            if args[0].endswith("insmod"):
                if insertion_status == "timeout":
                    raise subprocess.TimeoutExpired(args, options["timeout"])
                state.exists.return_value = insertion_status == 0
                return subprocess.CompletedProcess(args, insertion_status)
            self.assertEqual(args, ["/usr/sbin/rmmod", "hawkeye_native_diag"])
            state.exists.return_value = False
            return subprocess.CompletedProcess(args, 0)

        diagnostics = StringIO()
        with tempfile.TemporaryFile() as kmsg, redirect_stderr(diagnostics), \
                patch.object(duplex.os, "open", return_value=duplex.os.dup(kmsg.fileno())), \
                patch.object(duplex, "running_build", return_value=note_matches), \
                patch.object(duplex, "collect_bound", return_value=capture,
                             side_effect=capture if isinstance(capture, Exception) else None), \
                patch.object(farm_payload_smoke, "MODULE_STATE", state), \
                patch.object(duplex.subprocess, "run", side_effect=command):
            try:
                result = duplex.run(duplex.StderrBoard(board), payload, pace, {"sof_sha256": SOF}, b"fixture", 3)
            except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
                result = error
        return result, calls, board, diagnostics.getvalue()

    def test_clean_binary_and_safe_terminal(self):
        result, calls, board, log = self.run_wrapper([START, PASS, FINISH])
        self.assertEqual(result, b"mock capture")
        self.assertIn("paced_duplex=1", calls[0])
        self.assertEqual(len(calls), 2)
        board.restore_decode.assert_called_once()
        self.assertEqual(log.count("HAWKEYE_FARM_PAYLOAD_SAFE"), 1)
        self.assertNotIn("HAWKEYE_PAYLOAD_RETAINED", log)

    def test_proven_failed_fence_or_capture_validation_can_restore(self):
        for records, capture, status, subprocess_count in (
                ([START, BAD_TERMINAL], b"", 0, 2),
                ([START, PASS, FINISH], ValueError("missing capture"), 0, 2),
                ([], b"", 1, 1)):
            with self.subTest(records=records, status=status):
                result, calls, board, log = self.run_wrapper(records, capture, status)
                self.assertIsInstance(result, Exception)
                self.assertEqual(len(calls), subprocess_count)
                board.restore_decode.assert_called_once()
                self.assertEqual(log.count("HAWKEYE_FARM_PAYLOAD_SAFE"), 1)

    def test_incomplete_quarantined_or_wrong_module_is_retained(self):
        for records, status, note in (([START, QUARANTINE], 0, True), ([START], 0, True),
                                      ([START, PASS, FINISH], 0, False), ([], "timeout", True)):
            with self.subTest(records=records, status=status, note=note):
                result, calls, board, log = self.run_wrapper(records, insertion_status=status, note_matches=note)
                self.assertIsInstance(result, Exception)
                self.assertEqual(len(calls), 1)
                board.restore_decode.assert_not_called()
                self.assertEqual(log.count("HAWKEYE_PAYLOAD_RETAINED"), 1)
                self.assertNotIn("HAWKEYE_FARM_PAYLOAD_SAFE", log)

    def test_campaign_classifies_only_matching_safe_marker(self):
        safe = "HAWKEYE_FARM_PAYLOAD_SAFE " + json.dumps({"bdf": BDF, "sof_sha256": SOF})
        passed = "HAWKEYE_FARM_PACED_DUPLEX_PASS " + json.dumps({"bdf": BDF, "sof_sha256": SOF})
        log = "\n".join((safe, passed))
        self.assertEqual(duplex.classify_transport(log, 0, SOF), "payload_pass")
        self.assertEqual(duplex.classify_transport(safe, 1, SOF), "payload_fail_safe")
        for data, status, image in ((log, 255, SOF), (log, 1, SOF), (log, 0, "c" * 64),
                                    (f"{log}\n{QUARANTINE}", 0, SOF), (f"{log}\n{safe}", 0, SOF)):
            self.assertEqual(duplex.classify_transport(data, status, image), "payload_hold")

    def test_receipt_rejects_wrong_binary_sof_and_retained_state(self):
        with tempfile.TemporaryDirectory() as directory:
            timing = Path(directory) / "timing.json"
            log = Path(directory) / "stderr.log"
            timing.write_text(json.dumps({"sof_sha256": SOF, "routed_timing_pass": True}))
            permit = {
                "bdf": BDF, "sof_sha256": SOF, "kernel_release": duplex.KERNEL_RELEASE,
                "module_sha256": duplex.MODULE_SHA256, "module_build_id": duplex.MODULE_BUILD_ID,
                "firmware_sha256": duplex.FIRMWARE_SHA256, "routed_timing_pass": True,
                "routed_timing_receipt_sha256": sha256(timing.read_bytes()).hexdigest(),
                "seconds": 3, "bytes": 177, "capture_sha256": "b" * 64,
            }
            entries = [START, PASS, FINISH,
                       "HAWKEYE_FARM_PAYLOAD_SAFE " + json.dumps({"bdf": BDF, "sof_sha256": SOF}),
                       "HAWKEYE_FARM_PACED_DUPLEX_PASS " + json.dumps(permit)]
            log.write_text("\n".join(entries))
            self.assertTrue(verified_farm_receipt(log, timing, {"capture_sha256": "b" * 64}, 96, 177)["routed_timing_pass"])
            with self.assertRaises(ValueError):
                verified_farm_receipt(log, timing, {"capture_sha256": "e" * 64}, 96, 177)
            log.write_text("\n".join([*entries, QUARANTINE]))
            with self.assertRaises(ValueError):
                verified_farm_receipt(log, timing, {"capture_sha256": "b" * 64}, 96, 177)
            log.write_text("\n".join(entries))
            timing.write_text(json.dumps({"sof_sha256": "c" * 64, "routed_timing_pass": True}))
            with self.assertRaises(ValueError):
                verified_farm_receipt(log, timing, {"capture_sha256": "b" * 64}, 96, 177)

    def test_actual_stdout_descriptor_carries_only_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "mock.lock"
            script = """
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
from unittest.mock import patch
import farm_duplex_capture as d

lock = Path(sys.argv[1])
sys.argv = ["mock", "--seconds", "3"]
class Board:
    def log(self, name, fields):
        print(name, fields, flush=True)

def load(name):
    return Board() if name == "farm_bar0_smoke" else SimpleNamespace(FARM_LOCK=lock)

def run(board, payload, pace, permit, firmware, seconds):
    print("mock subprocess or inherited stdout log", flush=True)
    board.log("mock lock held", {})
    return bytes.fromhex("485750545230303100ff")

with patch.object(d, "check_install_directory"), patch.object(d, "load_installed", side_effect=load), \\
    patch.object(d, "checked_permit", return_value=({"mock_only": True}, b"mock")), \\
    patch.object(d, "run", side_effect=run), patch.object(d.os, "geteuid", return_value=0), \\
    patch.object(d.os, "fstat", return_value=SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=0, st_gid=0)):
    d.main()
"""
            result = subprocess.run([sys.executable, "-B", "-c", script, str(lock)],
                                    cwd=Path(__file__).parent, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(result.stdout, b"HWPTR001\x00\xff")
            self.assertIn(b"mock subprocess or inherited stdout log", result.stderr)
            self.assertIn(b"HAWKEYE_FARM_PACED_DUPLEX_PASS", result.stderr)

    def test_generator_pins_actual_bytes_and_timing_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            sof = base / "mock-only.sof"
            timing = base / "mock-timing.json"
            output = base / "unused-mock-stage"
            sof.write_bytes(b"mock only")
            actual = sha256(sof.read_bytes()).hexdigest()
            timing.write_text(json.dumps({"sof_sha256": actual, "routed_timing_pass": False}))
            with self.assertRaises(ValueError):
                generate(sof, timing, output)
            timing.write_text(json.dumps({"sof_sha256": SOF, "routed_timing_pass": True}))
            with self.assertRaises(ValueError):
                generate(sof, timing, output)
            timing.write_text(json.dumps({"sof_sha256": actual, "routed_timing_pass": True}))
            config = generate(sof, timing, output)
            installer = (output / "install_farm_duplex.py").read_bytes()
            self.assertEqual(config["installer_sha256"], sha256(installer).hexdigest())
            self.assertEqual(config["module_build_id"], duplex.MODULE_BUILD_ID)
            compile(installer, "mock-installer.py", "exec")


if __name__ == "__main__":
    unittest.main()
