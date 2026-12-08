#!/usr/bin/env python3
"""Exercise the fixed PR package and its farm replay without opening hardware."""

from contextlib import nullcontext
import fcntl
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import farm_pr_playlist as farm
import prepare_pr_playlist as prepare
from pr_playlist_capture import plan_for_image


EXPIRY = "20990101000000Z"
BASE_ID = "a" * 64


class PlaylistTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.project = self.directory / "project"
        self.output_files = self.project / "output_files"
        self.output_files.mkdir(parents=True)
        self.fixture_root = self.directory / "fixtures"
        self.package = self.directory / "staged"
        self.builds = dict.fromkeys(prepare.REVISIONS, self.project)

    def make_project(self):
        base = prepare.SOF_REVISION
        revisions = (base, *prepare.REVISIONS.values())
        entry = {"project": base, "device": prepare.DEVICE, "expected_base_id": BASE_ID, "revisions": {},
                 "geometry_1440": {"persona_id": 10, "revision": prepare.REVISIONS[10]}}
        for revision in revisions:
            src = self.project / f"{revision}.qsf"
            src.write_text(revision + "\n")
            entry["revisions"][revision] = {"qsf_sha256": prepare.pin(src)}
            (self.output_files / f"{revision}.fit.summary").write_text(f"Successful {prepare.DEVICE}\n")
            (self.output_files / f"{revision}.sta.summary").write_text(
                "".join(f"Type : {check} 'clock'\nSlack : 0.125\n" for check in farm.CHECKS)
            )
            asm = "Info (14757): The PR bitstream ID is 0x12345678\nQuartus Prime Assembler was successful\n"
            if revision != base:
                asm += (f"Using revision output_files/{base}.codec_partition.pmsf as a baseline\n"
                        f"Using revision output_files/{base}.static.msf as a baseline for static mask verification\n"
                        f"Using revision output_files/{base}.sof as a baseline for root region logic preservation verification\n")
                (self.output_files / f"{revision}.codec_partition.rbf").write_text(revision + " partial\n")
            (self.output_files / f"{revision}.asm.rpt").write_text(asm)
        (self.project / "preparation.json").write_text(json.dumps(entry))
        (self.project / f"{base}.sv").write_text(f"BASE_ID = 256'h{BASE_ID}\n")
        (self.project / "pr_static.qdb").write_bytes(b"static partition")
        for suffix in ("sof", "codec_partition.pmsf", "static.msf"):
            (self.output_files / f"{base}.{suffix}").write_text(suffix + " reference\n")

    def make_fixtures(self):
        fixtures = {}
        for persona, (name, _, suffix) in prepare.FIXTURES.items():
            source = self.fixture_root / name
            source.mkdir(parents=True)
            rows = []
            for index in range(6):
                input_stem = "input" if persona == 10 else "frame"
                output_stem = "expected" if persona == 10 else "frame"
                packet = source / f"{input_stem}-{index}.{suffix}"
                oracle = source / f"{output_stem}-{index}.obu"
                packet.write_text(f"input persona {persona} picture {index}\n")
                oracle.write_text(f"encoded persona {persona} picture {index}\n")
                rows.append({"input_bytes": packet.stat().st_size, "output_bytes": oracle.stat().st_size,
                             "input_sha256": prepare.pin(packet), "output_sha256": prepare.pin(oracle),
                             "pts": index * 3000, "random_access": index % 3 == 0, "keyframe": index % 3 == 0})
            manifest = source / "manifest.json"
            size = [2560, 1440] if persona == 10 else [1920, 1080]
            manifest.write_text(json.dumps({"persona_id": persona, "output_size": size, "frames": rows}))
            fixtures[persona] = (name, prepare.pin(manifest), suffix)
        return fixtures

    def seal(self):
        self.make_project()
        with patch.object(prepare, "FIXTURES", self.make_fixtures()):
            result = prepare.stage(self.project, self.builds, self.fixture_root, self.package, EXPIRY)
        for name, expected in result.items():
            self.assertEqual(prepare.pin(self.package / name), expected)
        image = self.output_files / f"{prepare.SOF_REVISION}.sof"
        return plan_for_image(self.package / "plan.json", image)

    def test_stage_and_copy_verify_every_installed_byte(self):
        plan = self.seal()
        installer = runpy.run_path(str(self.package / "install_farm_pr_playlist.py"))
        files = installer["FILES"]
        self.assertEqual(installer["DEADLINE"].strftime(prepare.UTC_FORMAT), EXPIRY)
        self.assertEqual(installer["COMMAND"], "/usr/bin/python3 -IB /root/hawkeye-pr-playlist/farm_pr_playlist.py")
        self.assertEqual(set(files), {str(p.relative_to(self.package)) for p in self.package.rglob("*")
                                      if p.is_file() and p.name != "install_farm_pr_playlist.py"})
        installed = self.directory / "copied"
        installed.mkdir()
        for name, digest in files.items():
            installer["verify_copy"](self.package, installed, name, digest)
            self.assertEqual(prepare.pin(installed / name), digest)
        self.assertEqual(plan["host_binary"]["sha256"], files["hawkeye-pr-bar-replay"])
        words = subprocess.check_output([installed / "hawkeye-pr-bar-replay", "layout-av1-1440p"], text=True)
        descriptor = sum(int(word, 16) << (32 * index) for index, word in enumerate(words.split()))
        self.assertEqual((descriptor >> 194) & ((1 << 64) - 1), 0xb40000)

        altered = plan["segments"][1]["partial"]["path"]
        (self.package / altered).write_bytes(b"wrong partial")
        with self.assertRaisesRegex(RuntimeError, "staged package differs"):
            installer["verify_copy"](self.package, installed, altered, files[altered])
        link = self.package / "link.rbf"
        link.symlink_to(self.package / altered)
        with self.assertRaisesRegex(RuntimeError, "unexpected staged path"):
            installer["verify_copy"](self.package, installed, link.name, files[altered])

    def test_negative_timing_and_unmatched_static_qdb_cannot_stage(self):
        self.make_project()
        report = self.output_files / f"{prepare.REVISIONS[10]}.sta.summary"
        valid = report.read_text()
        report.write_text(valid.replace("Slack : 0.125", "Slack : -0.001", 1))
        with self.assertRaisesRegex(ValueError, "misses routed Setup"):
            prepare.stage(self.project, self.builds, self.fixture_root, self.package, EXPIRY)
        self.assertFalse(self.package.exists())
        report.write_text(valid)
        other = self.directory / "other"
        other.mkdir()
        for name in ("preparation.json", f"{prepare.REVISIONS[10]}.qsf"):
            (other / name).write_bytes((self.project / name).read_bytes())
        (other / "pr_static.qdb").write_bytes(b"a different static partition")
        mismatched = {**self.builds, 10: other}
        with self.assertRaisesRegex(ValueError, "wrong static QDB"):
            prepare.stage(self.project, mismatched, self.fixture_root, self.package, EXPIRY)
        self.assertFalse(self.package.exists())

    def test_six_segments_use_fenced_identity_and_wide_aperture(self):
        plan = self.seal()
        captured = self.directory / "capture"
        captured.mkdir()
        persona, generation, drained_at = 1, 1, 0
        operations = []
        link = {"pci_id": "1172:0001", "speed": "8.0 GT/s PCIe", "width": 8}

        class Guard:
            def memory_decode(self):
                return nullcontext(Path("/offline/fake-bar/resource0"))

            def snapshot(self, _device):
                return dict(link)

        def invoke(_binary, _bar, operation, *args, stdin=None, timeout=15):
            nonlocal persona, generation, drained_at
            if operation == "drain-pr":
                drained_at += 1
                return {"persona": str(persona), "generation": str(generation), "drained_ns": str(drained_at)}
            if operation == "load-verified":
                base_id, version, persona = args
                generation += 1
                self.assertEqual((base_id, version, timeout), (BASE_ID, 1, 180))
                self.assertEqual(fcntl.fcntl(stdin, fcntl.F_GET_SEALS),
                                 fcntl.F_SEAL_SEAL | fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK)
                part = plan["segments"][generation - 1]["partial"]["path"]
                image = stdin.read()
                self.assertEqual(image, (self.package / part).read_bytes())
                return {"persona": str(persona), "generation": str(generation), "image_bytes": str(len(image))}
            operations.append(operation)
            stream, sequence, pts, dts, random_access, packet, picture, *expectation = args
            frame = plan["segments"][generation - 1]["frames"][sequence]
            oracle = (self.package / frame["output"]["path"]).read_bytes()
            self.assertEqual((stream, pts, dts, random_access), (0, frame["pts"], frame["dts"], int(frame["random_access"])))
            self.assertEqual(prepare.pin(packet), frame["input"]["sha256"])
            self.assertEqual((operation, expectation), ("frame-av1-1440p", [len(oracle), int(frame["keyframe"])])
                             if persona == 10 else ("frame", []))
            picture.write_bytes(oracle)
            return {"stream": "0", "sequence": str(sequence), "generation": str(generation),
                    "keyframe": str(int(frame["keyframe"])), "bytes": str(len(oracle))}

        with patch.object(farm, "INSTALL", self.package), patch.object(farm, "trust", lambda path: path), \
                patch.object(farm, "invoke", invoke):
            farm.verify_assets(plan)
            record, captures = farm.replay(Guard(), plan, captured)
            self.assertEqual(len(captures), 6)
            self.assertEqual(operations, ["frame"] * 24 + ["frame-av1-1440p"] * 6 + ["frame"] * 6)
            segments = json.loads(record.read_text())["segments"]
            self.assertEqual([(item["persona"], item["height"]) for item in segments], list(farm.SEQUENCE))
            self.assertEqual([item["generation"] for item in segments], list(range(1, 7)))
            self.assertTrue(all(item["pcie_link"] == link for item in segments))
            asset = self.package / plan["segments"][4]["partial"]["path"]
            asset.write_bytes(b"altered partial")
            with self.assertRaisesRegex(RuntimeError, "sealed asset changed"):
                farm.verify_assets(plan)


if __name__ == "__main__":
    unittest.main()
