import unittest
from tools.review_clock import effective, same_snapshot, status_fields


class ClockTests(unittest.TestCase):
    def test_no_extension(self):
        self.assertTrue(effective(100, 100))
        self.assertTrue(effective(99, 100))
        for expiry in (98, 101, 99.0, False, "99"):
            self.assertFalse(effective(expiry, 100))

    def test_exact_other_fields(self):
        def rows(epoch, counter=12, ref=0):
            return [{}, {}, {}, dict(status=f"expires={epoch} done={counter}", refs=ref)]
        self.assertTrue(same_snapshot(rows(100), rows(99), 100))
        self.assertTrue(same_snapshot(rows(99), rows(100), 100))
        self.assertFalse(same_snapshot(rows(100), rows(99, 13), 100))
        self.assertFalse(same_snapshot(rows(100), rows(99, ref=1), 100))
        for invalid in (101, 98):
            with self.assertRaises(ValueError):
                same_snapshot(rows(100), rows(invalid), 100)

    def test_missing_or_duplicate(self):
        for s in ("", "a=1", "expires=100 expires=99", "a=1 a=2 expires=99"):
            with self.assertRaises(ValueError):
                status_fields(s, 100)
