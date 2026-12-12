import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paired_frames import Completion, Pairer, PairingError, PairRecorder, parse_cpr3, parse_cpr5


def completion(kind, frame=1, **kwargs):
    fields = dict(stream=kind, epoch=7, frame_id=frame, timestamp=frame * 100,
                  timestamp_hz=3000, width=4, visible_height=2, coded_height=2,
                  payload=b'\x01' * (12 if kind == 'raw' else 3))
    fields.update(kwargs)
    return Completion(**fields)


class PairedTests(unittest.TestCase):
    def test_both_orders_and_recorded_clock(self):
        p = Pairer()
        self.assertIsNone(p.push(completion('av1')))
        first = p.push(completion('raw'))
        self.assertIsNone(p.push(completion('raw', 3)))
        second = p.push(completion('av1', 3))
        p.finish()
        with tempfile.TemporaryDirectory() as tmp:
            r = PairRecorder(Path(tmp) / 'capture', 4, 2, save_raw=True)
            r.write(first)
            r.write(second)
            m = r.close(p.counts)
            data = (r.path / 'camera-fpga-av1.ivf').read_bytes()
            self.assertEqual(struct.unpack_from('<IIII', data, 16), (3000, 1, 2, 0))
            self.assertEqual(struct.unpack_from('<IQ', data, 32), (3, 0))
            self.assertEqual(struct.unpack_from('<IQ', data, 47), (3, 200))
            self.assertEqual(m['frames'][1]['frame_id'], 3)
            self.assertEqual(len((r.path / 'reference.i420').read_bytes()), 24)
            self.assertEqual(json.loads((r.path / 'manifest.json').read_text())['counters']['pairs'], 2)

    def test_cpr3_adapter(self):
        footer = struct.pack('<QQI12s4sHHIIHHH10s', 42, 12345, 187500000, bytes(12),
                             b'CPR3', 3, 64, 3, 12, 4, 2, 2, bytes(10))
        av1, raw = parse_cpr3(b'abc' + bytes(12) + footer, 9)
        pairer = Pairer()
        self.assertIsNone(pairer.push(av1))
        pair = pairer.push(raw)
        self.assertEqual((pair.raw.frame_id, pair.raw.timestamp, pair.raw.epoch), (42, 12345, 9))
        with self.assertRaises(PairingError): parse_cpr3(b'abc' + bytes(12) + footer[:-1] + b'x', 9)

    def test_recording_sample_keeps_all_capture_metadata(self):
        pairer = Pairer()
        with tempfile.TemporaryDirectory() as tmp:
            recorder = PairRecorder(Path(tmp) / 'capture', 4, 2, av1_sample_frames=2)
            for frame in (4, 5, 6):
                pairer.push(completion('raw', frame))
                recorder.write(pairer.push(completion('av1', frame)))
            manifest = recorder.close(pairer.counts)
            data = (recorder.path / 'camera-fpga-av1.ivf').read_bytes()
            self.assertEqual(struct.unpack_from('<IIII', data, 16), (3000, 1, 2, 0))
            self.assertEqual(len(data), 62)
            self.assertEqual(manifest['av1_recorded_frames'], 2)
            self.assertEqual([frame['frame_id'] for frame in manifest['frames']], [4, 5, 6])
            self.assertEqual([frame['av1_recorded'] for frame in manifest['frames']],
                             [True, True, False])

    def test_cpr5_raw_prefix(self):
        raw_data = bytes(range(12))
        av1_data = b'abc'
        footer = struct.pack('<QQI12s4sHHIIHHH10s', 42, 12345, 187500000, bytes(12),
                             b'CPR5', 5, 64, 3, 12, 4, 2, 2, bytes(10))
        payload = raw_data + av1_data + footer
        raw, av1 = parse_cpr5(payload, 9)
        self.assertEqual(raw.payload, raw_data)
        self.assertEqual(av1.payload, av1_data)
        self.assertEqual((raw.frame_id, av1.frame_id, raw.timestamp), (42, 42, 12345))
        with self.assertRaises(PairingError):
            parse_cpr3(payload, 9)

    def test_failure_duplicate_mismatch_and_reset(self):
        p = Pairer(2, 2)
        p.push(completion('raw'))
        with self.assertRaises(PairingError): p.push(completion('raw'))
        with self.assertRaises(PairingError): p.push(completion('av1', timestamp=101))
        with self.assertRaises(PairingError): p.push(completion('raw'))
        with self.assertRaises(PairingError): p.push(completion('raw', 2, status=1))
        p.push(completion('raw', 3))
        p.reset(8)
        with self.assertRaises(PairingError): p.push(completion('av1', 3))
        self.assertEqual(p.counts['reset_unmatched'], 1)
        self.assertFalse(p.pending)

    def test_bounds_missing_and_bad_size(self):
        p = Pairer(1, 1)
        p.push(completion('raw'))
        with self.assertRaises(PairingError): p.push(completion('raw', 2))
        with self.assertRaises(PairingError): p.finish()
        with self.assertRaises(PairingError): p.push(completion('raw', 3, payload=b'x'))
        self.assertEqual(p.counts['missing'], 1)


if __name__ == '__main__': unittest.main()
