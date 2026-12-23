"""Offline release checks. Run python3 -B pilot/reproduce/test_verify.py from fpv800."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release
import verify

OLD = b'Wed Dec 23 01:18:38 2026'
NEW = b'Sun Jan  3 12:34:56 2027'
# Deliberately include another date in the payload. Only the header can change.
RAW = b'LSCC\xff\x00Test\x00Date: ' + OLD + b'\x00Bitstream CRC: 0x1234\x00\x01\x02Date: ' + OLD + b'\x00'
NEW_RAW = RAW.replace(OLD, NEW, 1)


class Scratch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


class Bitstream(Scratch):
    def setUp(self):
        super().setUp()
        self.route = self.root / 'route'
        self.route.mkdir()
        (self.route / 'drc.log').write_text(verify.VERSION + '\ndrc returned with no errors or warnings\n')
        (self.route / 'bitgen.log').write_text(
            verify.VERSION + '\nTotal number of constraints dropped: 0\n'
            'DRC detected 0 errors and 0 warnings.\nBitstream generation complete!\n')
        self.raw = self.route / 'routed.bit'
        self.raw.write_bytes(RAW)
        self.ref = verify.bit_signature(self.route)

    def compare(self, data):
        self.raw.write_bytes(data)
        return verify.compare_bit(verify.bit_signature(self.route), self.ref)

    def test_date_only_release_keeps_raw_file(self):
        exact = self.compare(RAW)
        self.assertTrue(exact['byte_identical'])
        self.assertFalse(exact['date_only_difference'])
        result = self.compare(NEW_RAW)
        self.assertTrue(result['date_only_difference'] and result['payload_identical'])
        self.assertFalse(result['byte_identical'])
        ref = self.root / 'ref.json'
        ref.write_text(json.dumps({'F': {'bit': self.ref}}))
        audit = dict(arch='F', stage='bitgen', status='PASS', bit=result)
        (self.root / 'final-audit.json').write_text(json.dumps(audit))
        with patch.object(release, 'REFERENCE', ref), redirect_stdout(io.StringIO()), \
                patch.object(release, 'golden', return_value=hashlib.sha256(RAW).hexdigest()):
            release.compare(self.root, 'F')
            self.assertEqual(self.raw.read_bytes(), NEW_RAW)
            self.assertEqual((self.root / 'release.bit').read_bytes(), RAW)
            self.raw.write_bytes(RAW)
            with self.assertRaisesRegex(ValueError, 'changed after signoff'):
                release.compare(self.root, 'F')

    def test_every_nondate_byte_is_checked(self):
        start = NEW_RAW.index(NEW)
        for i in range(len(NEW_RAW)):
            if not start <= i < start + len(NEW):
                altered = bytearray(NEW_RAW)
                altered[i] ^= 1
                with self.subTest(offset=i), self.assertRaises(ValueError):
                    self.compare(altered)

    def test_bad_date_duplicate_header_and_length(self):
        for data in (RAW.replace(OLD, b'?' * len(OLD), 1),
                     RAW.replace(OLD, OLD + b'\x00Date: ' + NEW, 1), RAW[:-1], RAW + b'x'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.compare(data)

    def test_bitgen_without_clean_drc(self):
        log = self.route / 'bitgen.log'
        log.write_text(log.read_text().replace('0 warnings', '1 warnings'))
        with self.assertRaises(ValueError):
            self.compare(RAW)


class Inputs(Scratch):
    def setUp(self):
        super().setUp()
        (self.root / 'inputs').mkdir()
        names = ('pcie_ep.sv', 'lpddr4_mc.sv', 'pll_250.sv', 'generated_dct.sv', 'bridge.pdc')
        self.files = ['map.tcl'] + ['inputs/' + name for name in names]
        for name in self.files:
            (self.root / name).write_text(name)
        self.manifest = self.root / 'inputs.sha256'
        self.ref = self.rehash()

    def rehash(self):
        values = {name: hashlib.sha256((self.root / name).read_bytes()).hexdigest()
                  for name in self.files}
        self.manifest.write_text(''.join(f'{h}  {k}\n' for k, h in values.items()))
        return values

    def test_regenerated_vendor_files_only(self):
        self.assertEqual(verify.check_inputs('H', self.root, self.ref, False)['regenerated_sha256'], {})
        for name in self.files:
            with self.subTest(name=name):
                file = self.root / name
                file.write_text('changed')
                updated = self.rehash()
                with self.assertRaises(ValueError):
                    verify.check_inputs('H', self.root, self.ref, False)
                if name in ('inputs/pcie_ep.sv', 'inputs/lpddr4_mc.sv'):
                    result = verify.check_inputs('H', self.root, self.ref, True)
                    self.assertEqual(result['regenerated_sha256'], {name: updated[name]})
                else:
                    with self.assertRaises(ValueError):
                        verify.check_inputs('H', self.root, self.ref, True)
                file.write_text(name)

    def test_f_does_not_accept_lpddr4_as_a_regenerated_input(self):
        # Even a supplied inventory containing the H controller must not
        # enable the H-specific source exception for F.
        (self.root / 'inputs/lpddr4_mc.sv').write_text('changed')
        self.rehash()
        with self.assertRaises(ValueError):
            verify.check_inputs('F', self.root, self.ref, True)

    def test_stale_vendor_digest(self):
        (self.root / 'inputs/pcie_ep.sv').write_text('changed after manifest')
        with self.assertRaises(ValueError):
            verify.check_inputs('H', self.root, self.ref, True)

    def test_extra_missing_duplicate_or_unsafe_manifest_row(self):
        rows = self.manifest.read_text().splitlines(keepends=True)
        for content in (rows[:-1], rows + rows[:1], [rows[0].replace('map.tcl', '../map.tcl')] + rows[1:]):
            self.manifest.write_text(''.join(content))
            with self.assertRaises(ValueError):
                verify.check_inputs('H', self.root, self.ref, True)
        self.files.append('inputs/extra.sv')
        (self.root / self.files[-1]).write_text('extra')
        self.rehash()
        with self.assertRaises(ValueError):
            verify.check_inputs('H', self.root, self.ref, True)


class Reports(unittest.TestCase):
    def test_cdc_inventory_preserves_duplicates(self):
        rows = ['a from dma to codec', 'b from dma to codec']
        self.assertEqual(verify.rows_signature(rows), verify.rows_signature([rows[1], 'a  from dma to codec']))
        for changed in ([rows[0]] * 2, rows + rows[:1], rows[:1]):
            self.assertNotEqual(verify.rows_signature(rows), verify.rows_signature(changed))

    def test_timing_report_ignores_date_but_checks_slack(self):
        report = 'Timing\n' + OLD.decode() + '\nendpoint | 0.020 ns\n'
        new = report.replace(OLD.decode(), NEW.decode())
        self.assertEqual(verify.report_signature(report), verify.report_signature(new))
        self.assertNotEqual(verify.report_signature(report), verify.report_signature(new.replace('0.020', '0.021')))
        with self.assertRaises(ValueError):
            verify.report_signature(report + NEW.decode())


if __name__ == '__main__':
    unittest.main()
