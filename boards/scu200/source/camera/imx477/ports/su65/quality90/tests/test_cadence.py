"""Offline IVF cadence checks for the two fixed single-tile profiles."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import measure


# Fixed OBU prefixes and headers from a native one-tile Q80 capture.
TD = bytes.fromhex("1200")
SEQ = bytes.fromhex("0a0b00000042abbfc3f0000020")
I_HEADER = bytes.fromhex("120efe086f7fea00000020")
P_HEADER = bytes.fromhex("38020000083bf821b82ffd4000000200")
INTRA = TD + SEQ + b"\x32\x0c" + I_HEADER + b"\x80"
INTER = TD + b"\x32\x11" + P_HEADER + b"\x80"


class TestCadence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, packets):
        ivf = self.root/"stream.ivf"
        rows = []
        with ivf.open("wb") as out:
            out.write(measure.IVF_HEADER.pack(b"DKIF",0,32,b"AV01",1920,1088,30,1,len(packets),0))
            for i, packet in enumerate(packets):
                pts = 12+i
                rows.append(dict(frame_id=127+i, pts=pts, av1_packet_bytes=len(packet)))
                out.write(measure.IVF_FRAME.pack(len(packet), pts))
                out.write(packet)
        (self.root/"manifest.json").write_text(json.dumps(dict(av1_path=ivf.name, frames=rows)))
        return ivf

    def test_delivery_order_periodic(self):
        ivf = self.write([INTRA if i % 30 == 0 else INTER for i in range(61)])
        result = measure.check_cadence(self.root, "quality90g30")
        self.assertEqual(result["keyframe_indices"], [0,30,60])
        self.assertEqual(result["packets"], 61)
        self.assertEqual(result["ivf_sha256"], hashlib.sha256(ivf.read_bytes()).hexdigest())
        with self.assertRaisesRegex(ValueError, "expected inter at packet 30"):
            measure.check_cadence(self.root, "quality90")

    def test_original_only_first(self):
        self.write([INTRA]+[INTER]*60)
        self.assertEqual(measure.check_cadence(self.root, "quality90")["keyframe_indices"], [0])
        with self.assertRaisesRegex(ValueError, "expected key at packet 30"):
            measure.check_cadence(self.root, "quality90g30")

    def test_missing_or_early_key(self):
        for i in (0,29,31,60):
            with self.subTest(i=i):
                packets = [INTRA if k % 30 == 0 else INTER for k in range(61)]
                packets[i] = INTER if packets[i] == INTRA else INTRA
                self.write(packets)
                with self.assertRaisesRegex(ValueError, f"packet {i}$"):
                    measure.check_cadence(self.root, "quality90g30")

    def test_parse_length_without_scanning_tile_payload(self):
        for size, leb in [(128, b"\x80\x01"), (16384, b"\x80\x80\x01")]:
            body = (P_HEADER+INTRA).ljust(size, b"\x00")
            self.assertFalse(measure.packet_is_key(TD+b"\x32"+leb+body, 1))

    def test_reject_invalid_packets(self):
        for data in (b"", INTRA[:-1], INTER+b"\x00", TD+SEQ+INTER[2:],
                     TD+INTRA[2+len(SEQ):], TD+b"\x32\x80\x80\x80",
                     TD+b"\x32\x10"+P_HEADER, TD+b"\x32\x11\x80"+INTER[5:]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                measure.packet_is_key(data, 0)

    def test_truncated_and_trailing_data(self):
        for tail in (b"", b"\x00\x00"):
            ivf = self.write([INTRA])
            ivf.write_bytes(ivf.read_bytes()[:-1]+tail)
            with self.assertRaises(ValueError):
                measure.check_cadence(self.root, "quality90")


if __name__ == "__main__":
    unittest.main()
