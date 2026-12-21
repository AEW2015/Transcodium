"""Offline regression tests for campaign evidence. No device or remote access."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import unittest
from unittest.mock import patch

from tools import review_series as review


class LedgerTests(unittest.TestCase):
    def row(self, i, value=None):
        value = value or bytes([65 + i])
        return [7+i, 10*i+1, 10*i+3, 100+i, "in", 12, sha256(value).hexdigest(), len(value)]

    def file(self, entries, data, n):
        ref = [("in", self.row(i)[6]) for i in range(n)]
        return review.ledger(entries, 7, n, ref, False, BytesIO(data))

    def test_file_bytes(self):
        rows = [self.row(i) for i in range(3)]
        self.assertEqual(self.file(rows, b"ABC", 3), (1, []))
        for wrong in (b"AB", b"ABD", b"ABCA"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                self.file(rows, wrong, 3)

    def test_order_and_count(self):
        a, b, c = (self.row(i) for i in range(3))
        for entries in ([a, c], [a, b], [a, b, b], [b, a, c], [a, b, c, c]):
            with self.subTest(rows=entries), self.assertRaises(ValueError):
                self.file(entries, b"ABC", 3)
        for field, value in ((0, True), (1, a[1]), (2, a[2]), (3, a[3]), (4, "wrong"),
                             (5, 0), (5, 0x200001), (6, "wrong"), (7, 0x80000)):
            bad = b.copy()
            bad[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.file([a, bad, c], b"ABC", 3)

    def test_slot_limit(self):
        rows = [self.row(i) for i in range(7)]
        for i, row in enumerate(rows):
            row[2] += 100 + i
        self.assertEqual(self.file(rows[:6], b"ABCDEF", 6), (6, []))
        with self.assertRaisesRegex(ValueError, "seventh"):
            self.file(rows, b"ABCDEFG", 7)
        rows[6][1] = rows[0][2] + 1
        self.assertEqual(self.file(rows, b"ABCDEFG", 7), (6, []))

    def test_rate_must_fit_captured_span(self):
        row = self.row(0)
        row[2] = 2_000_000_001
        args = ([row], 7, 1, [("in", row[6])], False)
        with self.assertRaisesRegex(ValueError, "outside encode time"):
            review.ledger(*args, BytesIO(b"A"), encode_s=1.9)
        self.assertEqual(review.ledger(*args, BytesIO(b"A"), encode_s=2.0), (1, []))

    @patch.object(review, "PASS", 3)
    def test_stitched_cycle_restarts_at_pass_boundary(self):
        ref = [("in", self.row(i)[6]) for i in range(2)]
        def entries(s):
            return [self.row(i, bytes([ch])) for i, ch in enumerate(s)]
        peak, hashes = review.ledger(entries(b"ABAABA"), 7, 6, ref, True)
        self.assertEqual(peak, 1)
        self.assertEqual(len(hashes), 2)
        self.assertEqual(hashes[0], hashes[1])
        with self.assertRaisesRegex(ValueError, "hash mismatch at 3"):
            review.ledger(entries(b"ABABAB"), 7, 6, ref, True)
        with self.assertRaises(ValueError):
            review.ledger(entries(b"ABAAB"), 7, 5, ref, True)


class ComparisonTests(unittest.TestCase):
    def test_physical_handoff_required(self):
        binding = dict(schema=1, user_confirmed_cold=True, user_confirmed_warm=True,
                       source="operator review of user handoffs and captured PCI observations",
                       cold_boot="c", warm_boot="w", retrospective=False)
        cold = dict(boot="c", cold_cycle_complete=True, handed_back=True, answer="both powered back on")
        warm = dict(boot="w", warm_reboot_complete=True, handed_back=True, answer="warm reboot done")
        records = [binding, cold, warm]
        review.handoff_review(*records, "c", "w")
        for record in records:
            for key in record:
                for value in (None, False if key != "retrospective" else 0):
                    bad = deepcopy(records)
                    item = bad[records.index(record)]
                    if value is None:
                        del item[key]
                    else:
                        item[key] = value
                    with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                        review.handoff_review(*bad, "c", "w")
        with self.assertRaises(ValueError):
            review.handoff_review(binding, cold, dict(warm, boot="c"), "c", "w")

    def setUp(self):
        self.first = dict(factory_boot="a", boot="b", programmed_at=10, program_record="pr1",
                          receipt_chain="chain1", final="f1", kit="kit", pair="pair",
                          camera_mp4="cam", pass_digest="discard", completed=57377,
                          opens=11, discard_frames=54000,
                          samples=[dict(mode="minute", frames=1800, mp4="m")])
        self.second = dict(deepcopy(self.first), factory_boot="c", boot="d", programmed_at=20,
                           program_record="pr2", receipt_chain="chain2", final="f2")

    def test_distinct_boot_evidence_is_not_release(self):
        check = review.compare(self.first, self.second)
        self.assertEqual(check["discard_frames"], 108000)
        self.assertEqual(check["completed"], 114754)
        self.assertTrue(check["operator_review_required"])
        self.assertFalse(check["qualified"])
        self.assertFalse(check["sustained_rate_qualified"])

    def test_duplication_and_mismatch(self):
        for key in ("factory_boot", "boot", "programmed_at", "program_record", "receipt_chain", "final"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                review.compare(self.first, dict(self.second, **{key: self.first[key]}))
        for key in ("kit", "pair", "camera_mp4", "pass_digest", "opens", "completed", "discard_frames"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                review.compare(self.first, dict(self.second, **{key: "changed"}))
        self.second["samples"][0]["mp4"] = "wrong"
        with self.assertRaisesRegex(ValueError, "different media"):
            review.compare(self.first, self.second)


if __name__ == "__main__":
    unittest.main()
