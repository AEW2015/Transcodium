#!/usr/bin/env python3
"""Check the bounded and qualification-size compact native journal parser."""

from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

HAWKEYE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HAWKEYE / "transcoder/bench"), str(HAWKEYE)]
from verify_prores_camera_native import capture_rows, PCM_HEADER, PCM_ROW
from verify_paced_trace import score


def capture_fixture(group, count, persona=4):
    start = 1_000_000_000
    period = 31_250_000
    packets = [index.to_bytes(3, "little") for index in range(group)]
    frames = [dict(fixture_index=index, original_index=index, input_bytes=4, output_bytes=len(packet),
                   input_sha256=sha256(bytes([index])).hexdigest(), output_sha256=sha256(packet).hexdigest(),
                   keyframe=True) for index, packet in enumerate(packets)]
    retained = b"".join(packets)
    host = {"release_count": count, "manifest_sha256": "00"*32, "capture_sha256": sha256(retained).hexdigest(),
            "persona_id": persona}
    data = bytearray(PCM_HEADER.pack(b"HWPPCM01", 32, count, group, persona, 1, start, start + count * period,
                                    0, 0, bytes.fromhex(host["manifest_sha256"])))
    for sequence in range(count):
        index = sequence % group
        release = start + sequence * period
        data += PCM_ROW.pack(sequence, index, 1, 0, len(packets[index]), release, release + 10,
                             release + 20, release + 30, release + 40, bytes.fromhex(frames[index]["output_sha256"]))
    return data + retained, host, frames, retained


class ProResCameraJournal(unittest.TestCase):
    def test_replay_preserves_group_and_duration(self):
        for group, count in ((12, 96), (60, 19_200)):
            with self.subTest(group=group), TemporaryDirectory() as directory:
                data, host, frames, retained = capture_fixture(group, count)
                capture = Path(directory) / "journal.bin"
                capture.write_bytes(data)
                start, drained, trace, encoded, _ = capture_rows(capture, host, frames, True)
                self.assertEqual(encoded, retained)
                header = {"scheduled_fps": 32, "output_size": [1920, 1080], "persona_id": 4,
                          "release_clock": "CLOCK_MONOTONIC", "start_ns": start, "drained_ns": drained,
                          "outstanding_at_drain": 0, "transport": "mock", "routed_timing_pass": False}
                result = score([header, *trace], {"persona_id": 4, "frames": frames}, 32, count // 32, 50_000_000, 2)
                self.assertEqual(result["completed_pictures"], count)
                self.assertEqual(result["distinct_input_access_units"], group)
                self.assertFalse(result["qualified"])

    def test_rejects_incorrect_late_oracle(self):
        data, host, frames, _ = capture_fixture(60, 19_200)
        data[PCM_HEADER.size + 18_000 * PCM_ROW.size + PCM_ROW.size - 1] ^= 1
        with TemporaryDirectory() as directory:
            capture = Path(directory) / "journal.bin"
            capture.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "picture 18000"):
                capture_rows(capture, host, frames, True)

    def test_sustained_av1_binds_persona_and_retains_original_group(self):
        data, host, frames, retained = capture_fixture(60, 19_200, persona=1)
        with TemporaryDirectory() as directory:
            capture = Path(directory) / "journal.bin"
            capture.write_bytes(data)
            _, _, trace, encoded, _ = capture_rows(capture, host, frames, True)
            self.assertEqual(len(trace), 19_200)
            self.assertEqual(encoded, retained)
            with self.assertRaisesRegex(ValueError, "metadata differs"):
                capture_rows(capture, {**host, "persona_id": 4}, frames, True)


if __name__ == "__main__":
    unittest.main()
