"""Host-only checks for the fixed AV1 Event and AV2 Pilot replay profile."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drone_profiles import BASELINE, FIXED, PROFILES, TUNED, profile_id
from event_pilot import verify_modes
from record import PERIOD, ReplayParser
from av2_packet import packet
from cam8 import Parser


class ReplayProfileTest(unittest.TestCase):
    def test_fixed_mapping(self):
        self.assertEqual(FIXED, 0x80380A80)
        self.assertNotIn(FIXED, Parser.profiles)
        for profile in (BASELINE, TUNED, FIXED):
            self.assertEqual(profile_id(PROFILES[profile]), profile)
            self.assertIn(profile, ReplayParser.profiles)
        self.assertEqual(PROFILES[FIXED]['profile_select'], 'fixed_av1_event_av2_pilot')
        self.assertEqual(PROFILES[FIXED]['av2_spill_kib'], 96)
        with self.assertRaises(ValueError):
            profile_id(dict(PROFILES[FIXED], profile_select='independent_av1_av2'))

    def test_key_and_inter_headers(self):
        # Synthetic data exercises framing only. The adapter test compares
        # real FPGA-generated tiles against decoder-checked native packets.
        tile = bytes(range(128))
        parser = ReplayParser()
        for i in (0, 1, 2, 119):
            expected = packet(tile, i, ac=True, motion=True, adaptive=True, key_qindex=128)
            self.assertEqual(parser._packet2(tile, i, FIXED), expected)

    def test_applied_trace(self):
        log = ('profile frame=0 requested=EP applied=EP first_word=16388\n'
               'profile frame=1 requested=EP applied=EP first_word=16388\n'
               'PLAYBACK_PASS frames=2 beats_per_frame=129600 bursts_per_frame=8100\n')
        rows = [dict(frame=i, first_planar=16388, pair_done=3100000, period=PERIOD)
                for i in range(2)]
        verify_modes(log, rows, 2)
        for old, new in (('requested=EP', 'requested=PE'), ('applied=EP', 'applied=EE'),
                         ('frame=1', 'frame=0'), ('first_word=16388', 'first_word=16389'),
                         ('PLAYBACK_PASS', 'PLAYBACK_FAIL')):
            with self.subTest(field=old), self.assertRaises(ValueError):
                verify_modes(log.replace(old, new, 1), rows, 2)
        rows[1]['pair_done'] = PERIOD - 16388
        with self.assertRaises(ValueError):
            verify_modes(log, rows, 2)


if __name__ == '__main__':
    unittest.main()
