#!/usr/bin/env python3
"""Exercise the fixed permit gates with tiny offline fixtures."""

import ast
from hashlib import sha256
import json
from pathlib import Path
from struct import Struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from camera_native_campaign import checked_host, checked_module, digest, profile_for, reviewed_timing, stage_replay, write
import camera_native_farm as farm
from native_dma.slots.host.farm_duplex_capture import BDF, transcript_outcome
from verify_prores_camera_native import PCM_HEADER, PCM_ROW, capture_rows


class CameraCampaignTest(unittest.TestCase):
    base_id = "5" * 64
    build_id = "a" * 40

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sources = self.root / "host"
        self.sources.mkdir()
        self.firmware = self.sources / "blackmagic-prores-lt-p4-60.hwp"
        encoded = [bytes((index, 60)) for index in range(60)]
        inputs = [bytes((index,)) for index in range(60)]
        self.firmware.write_bytes(Struct("<8s120I").pack(b"HWPFX001", *([1] * 60), *([2] * 60)) +
                                  b"".join(part for packet in zip(inputs, encoded) for part in packet))
        frames = []
        for index, (packet, output) in enumerate(zip(inputs, encoded)):
            frames.append({"fixture_index": index, "input_bytes": len(packet), "output_bytes": len(output),
                           "input_sha256": sha256(packet).hexdigest(), "output_sha256": sha256(output).hexdigest()})
        self.host = {"base_id": self.base_id, "persona_id": 4, "group": 60, "duration_seconds": 600,
                     "release_count": 19200, "release_fps": 32, "firmware": f"hawkeye/{self.firmware.name}",
                     "compact_capture_limit": 84 + 92 * 19200 + 120, "minimum_configured_read_request_bytes": 256,
                     "frames": frames}
        (self.sources / "Makefile").write_text("obj-m := hawkeye_native_diag.o\n")
        (self.sources / "hawkeye_native_diag.c").write_text("/* hash fixture for this offline test */\n")
        native = self.sources / "native-fixture.json"
        write(native, self.host)
        self.host["manifest_sha256"] = digest(native)
        self.host["sources"] = {path.name: digest(path) for path in self.sources.iterdir()}
        self.host_file = self.sources / "host-source.json"
        write(self.host_file, self.host)
        self.module = self.root / "module.ko"
        self.module.write_bytes(b"reviewed module bytes")
        self.module_receipt = self.root / "module.json"
        self.build = {"kernel_release": farm.KERNEL, "base_id": self.base_id, "host_source_sha256": digest(self.host_file),
                      "compiled_sources": {name: self.host["sources"][name] for name in ("Makefile", "hawkeye_native_diag.c")},
                      "module_sha256": digest(self.module), "module_build_id": self.build_id}
        write(self.module_receipt, self.build)
        self.image = self.root / "fit" / "output_files" / "candidate.sof"
        self.image.parent.mkdir(parents=True)
        self.image.write_bytes(b"reviewed SRAM image bytes")
        write(self.image.parent.parent / "preparation.json",
              {"expected_base_id": self.base_id, "minimum_configured_read_request_bytes": 256})
        self.summary = self.image.with_suffix(".sta.summary")
        self.summary.write_text("".join(f"Type  : {check} 'clock'\nSlack : 0.052\n" for check in farm.CHECKS))
        self.global_path = self.root / "global.json"
        self.named_path = self.root / "named.json"
        base = {"base_id": self.base_id, "sof_sha256": digest(self.image), "routed_timing_pass": True}
        self.global_audit = {**base, "sta_summary_sha256": digest(self.summary)}
        write(self.global_path, self.global_audit)
        self.named_audit = {**base, "named_timing_pass": True, "routed_summary_sha256": digest(self.global_path)}
        write(self.named_path, self.named_audit)
        self.profile = profile_for(self.sources, self.host, self.firmware, self.host["compact_capture_limit"], self.build)

    def test_fixed_command_and_capture_reject_other_duration(self):
        host, firmware, limit = checked_host(self.sources)
        self.assertEqual((self.profile.group, self.profile.seconds, limit), (60, (600,), host["compact_capture_limit"]))
        template = farm.installer(self.profile, {}, {}, "20300102030405Z")
        ast.parse(template)
        rule, = [line for line in template.splitlines() if "NOPASSWD:" in line]
        self.assertEqual(rule.count("--seconds"), 1)
        self.assertIn("--seconds 600", rule)
        self.assertIn("operator == 'farmer'", template)
        self.assertIn("20300102030405Z", template)
        wrapper = farm.host_wrapper(self.profile, digest(firmware))
        self.assertIn("sys.argv[1:] == ['--seconds', '600']", wrapper)
        functions = {"__name__": "capture_fixture_test"}
        exec(farm.capture_helper(self.profile, host), functions)
        extent = functions["expected_capture_bytes"]
        self.assertEqual(extent(firmware.read_bytes(), 600), host["compact_capture_limit"])
        with self.assertRaisesRegex(RuntimeError, "duration differs"):
            extent(firmware.read_bytes(), 3)
        self.host_file.write_text(json.dumps({**host, "duration_seconds": 3, "release_count": 96}))
        with self.assertRaisesRegex(ValueError, "invalid fixed camera profile"):
            checked_host(self.sources)

    def test_wrong_firmware_or_compiled_sources_fail(self):
        with patch("camera_native_campaign.subprocess.check_output", side_effect=(
            f"Build ID: {self.build_id}\n", f"  [0] vermagic={farm.KERNEL} SMP"
        )):
            self.assertEqual(checked_module(self.sources, self.host, self.module, self.module_receipt), self.build)
        self.module_receipt.write_text(json.dumps({**self.build, "compiled_sources": {}}))
        with self.assertRaisesRegex(ValueError, "farm module receipt differs"):
            checked_module(self.sources, self.host, self.module, self.module_receipt)
        self.firmware.write_bytes(b"changed firmware")
        with self.assertRaisesRegex(ValueError, "staged host file differs"):
            checked_host(self.sources)

    def test_q116_sustained_binding_and_compact_journal(self):
        variant = farm.WIDE_AV1_Q116_SUSTAINED
        caps, filename, _ = farm.WIDE_AV1_VARIANTS[variant]
        firmware = self.firmware.with_name(filename)
        self.firmware.rename(firmware)
        frames = [{**row, "original_index": index, "source_pts": index * 1001,
                   "source_dts": index * 1001, "duration": 1001}
                  for index, row in enumerate(self.host["frames"])]
        retained = b"".join(bytes((index, 60)) for index in range(60))
        native = self.sources / "native-fixture.json"
        source = json.loads(native.read_text())
        source.update(persona_id=1, profile_variant=variant, firmware=f"hawkeye/{filename}",
                      frames=frames, distinct_source_pictures=60, c2h_capabilities=caps,
                      keyframe_policy="all-intra", source_time_base="1/30000",
                      capture_sha256=sha256(retained).hexdigest())
        native.write_text(json.dumps(source))
        host = {**source, "manifest_sha256": digest(native),
                "sources": {path.name: digest(path) for path in self.sources.iterdir() if path != self.host_file}}
        self.host_file.write_text(json.dumps(host))
        host, firmware, limit = checked_host(self.sources)
        profile = profile_for(self.sources, host, firmware, limit, self.build)
        self.assertEqual((profile.suffix, profile.seconds, profile.release_count, profile.compact),
                         ("hawkeye-blackmagic-lt-p1-600s-wide-q116", (600,), 19200, True))
        rule, = [line for line in farm.installer(profile, {}, {}, "20300102030405Z").splitlines()
                 if "NOPASSWD:" in line]
        self.assertEqual(rule.count("--seconds"), 1)
        self.assertIn("--seconds 600", rule)
        wrapper = farm.host_wrapper(profile, digest(firmware))
        self.assertIn("sys.argv[1:] == ['--seconds', '600']", wrapper)

        timing = self.root / "timing-q116.json"
        reviewed = reviewed_timing(self.image, self.global_path, self.named_path, host)
        write(timing, {**reviewed, "release_count": 96})
        with self.assertRaisesRegex(ValueError, "exact release count"):
            farm.package(profile, self.image, timing, self.module, self.root / "bad-admin", "20300102030405Z")
        timing.write_text(json.dumps({**reviewed, "release_count": 19200}))
        admin = self.root / "q116-admin"
        farm.package(profile, self.image, timing, self.module, admin, "20300102030405Z")
        self.assertEqual(json.loads((admin / "build.json").read_text())["release_count"], 19200)
        functions = {"__name__": "capture_fixture_test"}
        exec((admin / "farm_paced_capture.py").read_text(), functions)
        self.assertEqual(functions["expected_capture_bytes"](firmware.read_bytes(), 600),
                         host["compact_capture_limit"])
        with self.assertRaisesRegex(RuntimeError, "duration differs"):
            functions["expected_capture_bytes"](firmware.read_bytes(), 3)

        capture = self.root / "compact.bin"
        start = 1_000_000_000
        period = 31_250_000
        drained = start + 19200 * period
        with capture.open("wb") as stream:
            stream.write(PCM_HEADER.pack(b"HWPPCM01", 32, 19200, 60, 1, 1, start, drained, 0, 0,
                                         bytes.fromhex(host["manifest_sha256"])))
            for sequence in range(19200):
                index = sequence % 60
                release = start + sequence * period
                stream.write(PCM_ROW.pack(sequence, index, 1, 0, 2, release,
                                          release + 1, release + 2, release + 3, release + 4,
                                          bytes.fromhex(frames[index]["output_sha256"])))
            stream.write(retained)
        self.assertEqual(len(functions["read_capture"](capture, host["compact_capture_limit"], 600)),
                         host["compact_capture_limit"])
        _, _, rows, encoded, _ = capture_rows(capture, host, frames, True)
        self.assertEqual((len(rows), rows[-1]["fixture_index"], encoded), (19200, 59, retained))
        wrong = {**host, "manifest_sha256": "0" * 64}
        with self.assertRaisesRegex(ValueError, "compact capture metadata"):
            capture_rows(capture, wrong, frames, True)

    def test_full_clip_has_one_exact_release_count_in_both_capture_layouts(self):
        count, command_seconds = farm.FULL_CLIP_PICTURES, farm.FULL_CLIP_COMMAND_SECONDS
        sizes = [1] * (count * 2)
        firmware = Struct(f"<8s{count * 2}I").pack(b"HWPFX001", *sizes) + bytes(sum(sizes))
        for compact in (True, False):
            with self.subTest(compact=compact):
                profile = farm.Profile("approved", "", "camera.hwp", (command_seconds,), 4 if compact else 1,
                                       count, compact, self.base_id, "a" * 64, self.build_id, 64, release_count=count)
                functions = {"__name__": "capture_fixture_test"}
                exec(farm.capture_helper(profile, {"manifest_sha256": "b" * 64}), functions)
                expected = functions["CAPTURE_HEADER"].size + count * functions["FRAME_HEADER"].size + count
                self.assertEqual(functions["expected_capture_bytes"](firmware, command_seconds), expected)
                with self.assertRaisesRegex(RuntimeError, "duration differs"):
                    functions["expected_capture_bytes"](firmware, 3)
                records = [f"{BDF} HAWKEYE_NATIVE_BEGIN",
                           f"{BDF} HAWKEYE_NATIVE_PACED_DUPLEX_PASS sequence_count={count} capture_bytes={expected}",
                           f"{BDF} HAWKEYE_NATIVE_FINISH result=0 quarantined=0"]
                self.assertEqual(transcript_outcome(records, BDF, expected, command_seconds, release_count=count),
                                 (True, True, True))
                records[1] = records[1].replace(f"sequence_count={count}", "sequence_count=160")
                self.assertEqual(transcript_outcome(records, BDF, expected, command_seconds, release_count=count),
                                 (True, True, False))

    def test_wide_av1_uses_its_own_command_and_all_keyframes(self):
        fixture = self.root / "wide-fixture"
        fixture.mkdir()
        frames = []
        payload = bytearray(Struct("<8s12I").pack(b"HWPFX001", *([1] * 6), *([2] * 6)))
        for index in range(6):
            packet, output = bytes((index,)), bytes((index, 6))
            (fixture / f"frame-{index}.prores").write_bytes(packet)
            (fixture / f"frame-{index}.obu").write_bytes(output)
            payload.extend(packet + output)
            frames.append({**self.host["frames"][index], "original_index": index,
                           "output_sha256": sha256(output).hexdigest(), "random_access": 1, "keyframe": 1})
        manifest = fixture / "manifest.json"
        write(manifest, {"persona_id": 1, "frames": frames})
        for variant, capabilities, filename, suffix in (
            ("progressive-wide-av1", "0x00800002", "prores-lt-av1-wide-6.hwp", "-wide"),
            ("progressive-wide-av1-q118", "0x00800003", "prores-lt-av1-q118-wide-6.hwp", "-wide-q118"),
        ):
            with self.subTest(variant=variant):
                firmware = self.sources / filename
                firmware.write_bytes(payload)
                native = self.sources / "native-fixture.json"
                host = {"base_id": self.base_id, "persona_id": 1, "group": 6, "duration_seconds": 3,
                        "release_count": 96, "release_fps": 32, "firmware": f"hawkeye/{firmware.name}",
                        "profile_variant": variant, "c2h_capabilities": capabilities, "keyframe_policy": "all-intra",
                        "minimum_configured_read_request_bytes": 256, "fixture_manifest_sha256": digest(manifest),
                        "capture_sha256": sha256(b"".join(bytes((index, 6)) for index in range(6))).hexdigest(),
                        "frames": frames}
                native.write_text(json.dumps(host))
                host["manifest_sha256"] = digest(native)
                host["sources"] = {name: digest(self.sources / name) for name in (
                    "Makefile", "hawkeye_native_diag.c", "native-fixture.json", firmware.name)}
                self.host_file.write_text(json.dumps(host))
                checked, staged_firmware, limit = checked_host(self.sources)
                profile = profile_for(self.sources, checked, staged_firmware, limit, self.build)
                self.assertEqual((profile.suffix, profile.seconds), (f"hawkeye-blackmagic-lt-p1{suffix}", (3,)))
                self.assertIn(f"hawkeye/{firmware.name}", farm.host_wrapper(profile, digest(firmware)))
                staging = self.root / variant
                stage_replay(fixture, staging, checked)
                self.assertEqual(json.loads((staging / "replay/manifest.json").read_text())["frames"], frames)
                mismatched_caps = "0x00800003" if capabilities == "0x00800002" else "0x00800002"
                self.host_file.write_text(json.dumps({**checked, "c2h_capabilities": mismatched_caps}))
                with self.assertRaisesRegex(ValueError, "invalid fixed camera profile"):
                    checked_host(self.sources)

    def test_named_timing_and_stale_global_audit_fail(self):
        self.named_path.write_text(json.dumps({**self.named_audit, "named_timing_pass": False}))
        with self.assertRaisesRegex(ValueError, "image must pass"):
            reviewed_timing(self.image, self.global_path, self.named_path, self.host)
        self.named_path.write_text(json.dumps({**self.named_audit, "routed_summary_sha256": "0" * 64}))
        with self.assertRaisesRegex(ValueError, "image must pass"):
            reviewed_timing(self.image, self.global_path, self.named_path, self.host)

    def test_permit_binds_firmware_module_timing_and_image(self):
        reviewed = reviewed_timing(self.image, self.global_path, self.named_path, self.host)
        timing = self.root / "timing.json"
        write(timing, reviewed)
        output = self.root / "admin"
        farm.package(self.profile, self.image, timing, self.module, output, "20300102030405Z")
        build = json.loads((output / "build.json").read_text())
        self.assertEqual(build["firmware_sha256"], digest(self.firmware))
        self.assertEqual(build["module_sha256"], digest(self.module))
        self.assertEqual(build["routed_timing_receipt_sha256"], digest(timing))
        self.assertEqual(build["sof_sha256"], digest(self.image))
        self.assertEqual(build["minimum_configured_read_request_bytes"], 256)
        self.summary.write_text(self.summary.read_text() + "Type  : Setup 'slow'\nSlack : -0.012\n")
        timing.write_text(json.dumps({**reviewed, "sta_summary_sha256": digest(self.summary)}))
        with self.assertRaisesRegex(ValueError, "fails routed Setup"):
            farm.package(self.profile, self.image, timing, self.module, self.root / "fail", "20300102030405Z")
        self.assertFalse((self.root / "fail").exists())


if __name__ == "__main__":
    unittest.main()
