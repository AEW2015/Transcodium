#!/usr/bin/env python3
"""Offline contract tests with fake reports, PCI state and module subprocesses."""

from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import farm_stretch40_capture as runner
from generate_farm_stretch40_install import BENCH, generate
import stretch40_protocol as protocol
from verify_farm_stretch40_capture import campaign_profile, convert

sys.path.insert(0, str(BENCH / "native_dma"))
import farm_payload_smoke


ARCHIVE = os.environ.get("HAWKEYE_STRETCH40_ARCHIVE")
SOURCE = Path(ARCHIVE or ".") / "native-two-slot-paced-stretch40-v1"
HELD = SOURCE.parent / "native-two-slot-paced/final-module/prores-av1-6.hwp"
DETAIL = SOURCE / "high-detail-fixture/prores-av1-high-detail-6.hwp"
BDF = protocol.BDF
SOF = "a" * 64
FIT = "Fitter Status : Successful - mock\nRevision Name : mock\nTop-level Entity Name : mock\n"
FIT += "Family : Arria 10\nDevice : 10AX048E4F29E3SG\nTiming Models : Final\n"
STA = "Timing Analyzer Summary\n\n" + "\n".join(
    f"Type  : {kind} 'clk_125m'\nSlack : 0.304\nTNS   : 0.000\nCorner: Slow 900mV 100C Model\n"
    for kind in protocol.TIMING_CLASSES)
STA += "\nType  : Net Delay 'set_net_delay'\nSlack : 0.030\n"
BEGIN = f"5,100,0,-;hawkeye_native_diag {BDF}: HAWKEYE_NATIVE_BEGIN gen=3"
FINISH = f"5,102,0,-;hawkeye_native_diag {BDF}: HAWKEYE_NATIVE_FINISH result=0 quarantined=0"
QUARANTINE = f"3,102,0,-;hawkeye_native_diag {BDF}: HAWKEYE_NATIVE_QUARANTINE rc=-110"
IDENTITY = {"bdf": BDF, "sof_sha256": SOF}


def pass_line(profile):
    extent = protocol.PROFILES[profile]["capture_bytes"]
    return f"5,101,0,-;hawkeye_native_diag {BDF}: {runner.KERNEL_PASS} sequence_count=24000 capture_bytes={extent}"


def record(marker, data):
    return marker + " " + json.dumps(data, sort_keys=True)


def mock_artifacts(temp, fit=FIT, sta=STA, sof_header=b"SOF\0"):
    sof = temp / "mock.sof"
    sof.write_bytes(sof_header + b"synthetic test bytes only")
    sof.with_suffix(".fit.summary").write_text(fit)
    sof.with_suffix(".sta.summary").write_text(sta)
    timing = temp / "timing.json"
    timing.write_text(json.dumps({"sof_sha256": protocol.digest(sof.read_bytes()),
                                  "fit_summary_sha256": protocol.digest(fit.encode()),
                                  "sta_summary_sha256": protocol.digest(sta.encode()), "routed_timing_pass": True}))
    return sof, timing


class Stretch40FarmTest(unittest.TestCase):
    def run_mock(self, records, profile="held-out", collected=None, insertion=0, build_matches=True,
                 unload=0, existing=False, restore_error=None):
        board = Mock()
        board.topology.return_value = (object(), object())
        board.snapshot.return_value = {"command": 0, "enable_count": 0, "bar0_config": 0, "bar0_start": 4096}
        board.log.side_effect = lambda marker, data: print(record(marker, data))
        board.restore_decode.side_effect = restore_error
        state = Mock()
        state.exists.return_value = existing
        payload = SimpleNamespace(MODULE_STATE=state, verify_bar=Mock(), kernel_receipt=Mock(return_value=records),
                                  finish_transport=farm_payload_smoke.finish_transport)
        calls = []

        def command(args, **options):
            calls.append(args)
            if args[0].endswith("insmod"):
                if insertion == "timeout":
                    raise subprocess.TimeoutExpired(args, options["timeout"])
                state.exists.return_value = insertion == 0
                return subprocess.CompletedProcess(args, insertion)
            self.assertEqual(args, ["/usr/sbin/rmmod", "hawkeye_native_diag"])
            if unload:
                raise subprocess.CalledProcessError(unload, args)
            state.exists.return_value = False
            return subprocess.CompletedProcess(args, 0)

        diagnostics = StringIO()
        with TemporaryFile() as kernel, redirect_stderr(diagnostics), \
                patch.object(runner.os, "open", return_value=runner.os.dup(kernel.fileno())), \
                patch.object(runner, "running_build", return_value=build_matches), \
                patch.object(runner, "collect", return_value=(b"capture", 1, 600_000_000_001),
                             side_effect=collected), \
                patch.object(farm_payload_smoke, "MODULE_STATE", state), \
                patch.object(runner.subprocess, "run", side_effect=command):
            try:
                result = runner.run(runner.StderrBoard(board), payload, {"sof_sha256": SOF}, profile, ())
            except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
                result = error
        return result, calls, board, diagnostics.getvalue()

    def test_exact_profiles_retire_before_restoring(self):
        for profile in protocol.PROFILES:
            result, calls, board, log = self.run_mock([BEGIN, pass_line(profile), FINISH], profile)
            self.assertEqual(result[0], b"capture")
            self.assertEqual(len(calls), 2)
            detail = int(protocol.PROFILES[profile]["high_detail"])
            self.assertEqual(calls[0][-4:], ["paced_seconds=600", "paced_duplex=1", "paced_stretch40=1",
                                             f"paced_high_detail={detail}"])
            self.assertIn(f"paced_name={protocol.firmware_name(profile)}", calls[0])
            board.restore_decode.assert_called_once()
            self.assertEqual(log.count(runner.SAFE_MARKER), 1)

    def test_failed_capture_can_restore_only_with_a_proven_terminal(self):
        for records, fault, insertion, expected_calls in (
                ([BEGIN, FINISH.replace("result=0", "result=-84")], None, 0, 2),
                ([BEGIN, pass_line("held-out"), FINISH], ValueError("bad capture"), 0, 2),
                ([BEGIN, pass_line("held-out").replace("24000", "19200"), FINISH], None, 0, 2),
                ([BEGIN, pass_line("high-detail"), FINISH], None, 0, 2), ([], None, 1, 1)):
            with self.subTest(records=records, insertion=insertion):
                result, calls, board, log = self.run_mock(records, collected=fault, insertion=insertion)
                self.assertIsInstance(result, Exception)
                self.assertEqual(len(calls), expected_calls)
                board.restore_decode.assert_called_once()
                self.assertEqual(log.count(runner.SAFE_MARKER), 1)
                self.assertNotIn(runner.RETAINED, log)

    def test_retention_covers_missing_fence_timeout_wrong_device_and_cleanup_error(self):
        pass_held = pass_line("held-out")
        cases = [([BEGIN, QUARANTINE], {}, 1, False), ([BEGIN], {}, 1, False),
                 ([BEGIN, pass_held, FINISH, FINISH], {}, 1, False),
                 ([BEGIN, pass_held, FINISH.replace(BDF, "0000:03:00.0")], {}, 1, False),
                 ([BEGIN, pass_held, FINISH], {"build_matches": False}, 1, False),
                 ([], {"insertion": "timeout"}, 1, False), ([], {"existing": True}, 0, False),
                 ([BEGIN, pass_held, FINISH], {"unload": 1}, 2, False),
                 ([BEGIN, pass_held, FINISH], {"restore_error": ValueError("changed PCI state")}, 2, True)]
        for records, flags, expected_calls, restore in cases:
            with self.subTest(records=records, flags=flags):
                result, calls, board, log = self.run_mock(records, **flags)
                self.assertIsInstance(result, Exception)
                self.assertEqual(len(calls), expected_calls)
                self.assertEqual(board.restore_decode.called, restore)
                self.assertEqual(log.count(runner.RETAINED), 1)
                self.assertNotIn(runner.SAFE_MARKER, log)

    def test_campaign_classifier_holds_ambiguous_results(self):
        profile = "held-out"
        command, classify = campaign_profile(profile)
        self.assertEqual(command[-2:], ["--fixture", profile])
        safe = record(runner.SAFE_MARKER, IDENTITY)
        permit = {"sof_sha256": SOF, "routed_timing_receipt_sha256": "b" * 64,
                  "fit_summary_sha256": "c" * 64, "sta_summary_sha256": "d" * 64}
        receipt = {**protocol.profile_identity(permit, profile), "capture_sha256": "e" * 64,
                   "start_ns": 1, "drained_ns": 600_000_000_001}
        passed = record(runner.PASS_MARKER, receipt)
        good = "\n".join((BEGIN, pass_line(profile), FINISH, safe, passed))
        self.assertEqual(classify(good, 0, SOF), "payload_pass")
        self.assertEqual(classify(safe, 1, SOF), "payload_fail_safe")
        failures = ((good, 255, SOF), (good, 1, SOF), (good, 0, "f" * 64), (safe, 0, SOF),
                    (good + "\n" + QUARANTINE, 0, SOF), (good + "\n" + runner.RETAINED, 0, SOF),
                    (good + "\n" + safe, 0, SOF), (good.replace(passed, passed.replace("24000", "19200")), 0, SOF),
                    (good.replace("held-out", "high-detail"), 0, SOF), (good.replace(FINISH + "\n", ""), 0, SOF))
        for log, status, sof in failures:
            self.assertEqual(classify(log, status, sof), "payload_hold")

    @unittest.skipUnless(ARCHIVE, "requires the matching local 40 Hz replay archive")
    def test_both_exact_existing_captures_and_firmware(self):
        for fixture, path in (("held-out", HELD), ("high-detail", DETAIL)):
            with self.subTest(fixture=fixture):
                assets = protocol.firmware_assets(path.read_bytes(), fixture)
                capture = (SOURCE / f"{fixture}-40.bin").read_bytes()
                start, stop = protocol.validate_capture(capture, assets, fixture)
                self.assertGreater(stop - start, 599_975_000_000)
                with self.assertRaisesRegex(ValueError, "this module insertion"):
                    protocol.validate_capture(capture, assets, fixture, (start + 1, stop))
                with self.assertRaisesRegex(ValueError, "extent"):
                    protocol.validate_capture(capture[:-1], assets, fixture)
        with self.assertRaisesRegex(ValueError, "firmware extent or SHA"):
            protocol.firmware_assets(HELD.read_bytes(), "high-detail")

    @unittest.skipUnless(ARCHIVE, "requires the matching local 40 Hz replay archive")
    def test_capture_mutations_reject_early_late_or_wrong_payload(self):
        profile = "held-out"
        assets = protocol.firmware_assets(HELD.read_bytes(), profile)
        capture = bytearray((SOURCE / "held-out-40.bin").read_bytes())
        for position, message in ((0, "HWPTR040"), (24, "window"), (32, "tag or extent"),
                                  (32 + 40, "duplex boundaries"), (32 + 48, "encoded oracle")):
            capture[position] ^= 1 if position != 24 else 0x80
            if position == 24:
                previous = capture[24:32]
                capture[24:32] = b"\0" * 8
            with self.assertRaisesRegex(ValueError, message):
                protocol.validate_capture(capture, assets, profile)
            if position == 24:
                capture[24:32] = previous
            capture[position] ^= 1 if position != 24 else 0x80

    def test_generator_requires_all_routed_classes_and_exact_hashes(self):
        with TemporaryDirectory() as scratch:
            temp = Path(scratch)
            for bad_fit, bad_sta, sig, expected in (
                    (FIT, STA, b"junk", "signature"), (FIT.replace(protocol.DEVICE, "other"), STA, b"SOF\0", "Device"),
                    (FIT.replace("Successful", "Failed"), STA, b"SOF\0", "successful fit"),
                    (FIT, STA.replace("0.304", "-0.304", 1), b"SOF\0", "negative routed slack"),
                    (FIT, STA.replace("0.000", "-0.100", 1), b"SOF\0", "nonzero routed TNS"),
                    (FIT, STA.replace("Recovery", "Missing Recovery"), b"SOF\0", "must cover"),
                    (FIT, STA.replace("0.030", "-0.030"), b"SOF\0", "negative routed slack")):
                sof, timing = mock_artifacts(temp, bad_fit, bad_sta, sig)
                with self.assertRaisesRegex(ValueError, expected):
                    generate(sof, timing, temp / "out")
            sof, timing = mock_artifacts(temp)
            original = timing.read_bytes()
            for field in ("sof_sha256", "fit_summary_sha256", "sta_summary_sha256", "routed_timing_pass"):
                changed = json.loads(original)
                changed[field] = False
                timing.write_text(json.dumps(changed))
                with self.assertRaisesRegex(ValueError, "must bind"):
                    generate(sof, timing, temp / "out")
            timing.write_bytes(original)
            generated = generate(sof, timing, temp / "out")
            installer = (temp / "out/install_farm_stretch40.py").read_bytes()
            self.assertEqual(generated["installer_sha256"], protocol.digest(installer))
            self.assertEqual(generated["module_sha256"], protocol.MODULE_SHA256)
            self.assertEqual(generated["profiles"], protocol.PROFILES)
            self.assertIn(b'PROFILES = ("held-out", "high-detail")', installer)
            self.assertIn(b'NOTAFTER={expiry}', installer)
            compile(installer, "fake-installer.py", "exec")

    @unittest.skipUnless(ARCHIVE, "requires the matching local 40 Hz replay archive")
    def test_offline_receipt_converter_binds_mock_transcript_to_exact_bytes(self):
        with TemporaryDirectory() as scratch:
            temp = Path(scratch)
            sof, timing = mock_artifacts(temp)
            permit = generate(sof, timing, temp / "out")
            capture = SOURCE / "held-out-40.bin"
            captured = capture.read_bytes()
            start, drained = protocol.capture_header(captured, "held-out")
            exact = {**protocol.profile_identity(permit, "held-out"), "capture_sha256": protocol.digest(captured),
                     "start_ns": start, "drained_ns": drained}
            log = temp / "mock.log"
            safe = record(runner.SAFE_MARKER, {"bdf": BDF, "sof_sha256": permit["sof_sha256"]})
            pass_entries = [BEGIN, pass_line("held-out"), FINISH, safe]
            log.write_text("\n".join((*pass_entries, record(runner.PASS_MARKER, exact))))
            convert(sof, timing, HELD, capture, log, "held-out", temp / "trace", 0)
            self.assertEqual((temp / "trace/capture.obu").read_bytes(),
                             (SOURCE / "held-out-40-trace/capture.obu").read_bytes())
            with (temp / "trace/trace.jsonl").open() as stream:
                self.assertEqual(len(list(stream)), 24001)
            with self.assertRaisesRegex(ValueError, "lacks the matching"):
                convert(sof, timing, HELD, capture, log, "held-out", temp / "bad-exit", 255)
            for field in ("capture_sha256", "fit_summary_sha256", "routed_timing_receipt_sha256"):
                changed = {**exact, field: "d" * 64}
                log.write_text("\n".join((*pass_entries, record(runner.PASS_MARKER, changed))))
                with self.assertRaisesRegex(ValueError, "differs from the exact"):
                    convert(sof, timing, HELD, capture, log, "held-out", temp / "bad-pin", 0)

    def test_binary_stdout_isolated_from_diagnostics(self):
        with TemporaryDirectory() as tmp:
            lock = Path(tmp) / "fake.lock"
            script = '''
import json, stat, sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import farm_stretch40_capture as h
class Board:
    def log(self, name, fields):
        print(name, json.dumps(fields), flush=True)
def fake_run(*args):
    print("kernel chatter", flush=True)
    return b"HWPTR040\\x00\\xff", 1, 600000000001
sys.argv = ["fake", "--fixture", "high-detail"]
permit = {"sof_sha256": "a" * 64, "fit_summary_sha256": "b" * 64, "sta_summary_sha256": "c" * 64,
          "routed_timing_receipt_sha256": "d" * 64}
with patch.object(h, "trusted_install"), patch.object(h, "load_installed", return_value=Board()), \\
    patch.object(h, "checked_permit", return_value=(permit, ())), patch.object(h, "run", side_effect=fake_run), \\
    patch.object(h, "FARM_LOCK", Path(sys.argv[0] + ".lock")), patch.object(h.os, "geteuid", return_value=0), \\
    patch.object(h.os, "fstat", return_value=SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=0, st_gid=0)):
    h.FARM_LOCK = Path(%r)
    h.main()
''' % str(lock)
            result = subprocess.run([sys.executable, "-B", "-c", script], cwd=Path(__file__).parent,
                                    capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(result.stdout, b"HWPTR040\x00\xff")
            self.assertIn(b"kernel chatter", result.stderr)
            self.assertIn(runner.PASS_MARKER.encode(), result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
