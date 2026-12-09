#!/usr/bin/env python3
"""Exercise the shared receive-bank audit with portable TimeQuest report fixtures."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import audit_timing as audit


LAUNCH = "pcie|endpoint|native_hip|pld_clk"
LATCH = "pcie|endpoint|native_hip|wys~CORE_CLK_OUT"
HARD = "pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|wys"
SOURCE = HARD + "~pld_clk.reg"
LINK = "pcie|link_up_sync"
OLD_DATA = "pcie|application|rx_sample[103]"
QSF = f"{audit.PROJECT}.qsf"


def capture(bit):
    return f"{audit.SHARED_HIP_DATA}[{bit}]"


def place(target, site):
    return f"set_location_assignment {site} -to {{{target}}}"


def detail(target, check, site, ports):
    return "".join(f"Path #{index}: {check.title()} slack is 0.160\n"
                   f"; From Node ; {SOURCE} ;\n; To Node ; {target} ;\n"
                   f"; Launch Clock ; {LAUNCH} ;\n; Latch Clock ; {LATCH} ;\n"
                   f"; SDC Exception ; No SDC Exception on Path ;\n"
                   f"; {check.title()} Relationship ; {4.0 if check == 'setup' else 0.0} ;\n"
                   f"; uTco ; {HARD}|{port} ;\n; {site} ; {target}|d ;\n"
                   for index, port in enumerate(ports, 1))


class HipAuditTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.lines = [place(LINK, "FF_X14_Y21_N32"), place(capture(103), "FF_X17_Y20_N32"),
                      audit.hip_optimization(audit.HIP_RX_ERROR),
                      *(audit.hip_optimization(capture(bit)) for bit in range(256))]
        self.evidence = {"capture_profile": "shared-hip-rx", "previous_negative_data_bits": list(range(39)),
                         "capture_targets": [*(capture(bit) for bit in range(39)), capture(103), audit.HIP_RX_ERROR],
                         "shared_data_optimized_bits": 256, "fixed_shared_data_sites": {
                             capture(103): {"site": "FF_X17_Y20_N32", "control_endpoint": OLD_DATA,
                                            "control_minimum_ns": 0.559}}}

    def seal(self, *, legacy=False):
        qsf = "\n".join(self.lines) + "\n"
        qsf_sha = sha256(qsf.encode()).hexdigest()
        self.evidence["fit_qsf_sha256"] = qsf_sha
        identity = {"fit_qsf_sha256": qsf_sha}
        if not legacy:
            identity["hip_fit_evidence"] = self.evidence
        self.preparation = {"base_id_preimage": identity, "direct_files": {QSF: qsf_sha}, "expected_base_id":
                            sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}
        (self.root / QSF).write_text(qsf + 'set_global_assignment -name LAST_QUARTUS_VERSION "26.3.0"\n')
        (self.root / "preparation.json").write_text(json.dumps(self.preparation))

    def check_reports(self, *, duplicate=False, negative=False, wrong_port=False, wrong_eop_port=False,
                      missing_corner=False):
        self.seal()
        output = self.root / "out"
        output.mkdir()

        def timequest(_executable, _fit, _script, _log, settings, reports, location_count):
            locations, targets = {}, []
            for line in settings.read_text().splitlines():
                setting, target, value = line.split("\t")
                if setting == "location":
                    locations[target] = value
                else:
                    targets.append(target)
            self.assertEqual(int(location_count), len(locations))
            reports.mkdir()
            header = "report\tcorner\tcheck\tlogical\tcapture\tpaths\tlaunch_clock\tcapture_clock"
            rows = [header]
            groups = [(target, target) for target in sorted(locations.keys() | set(targets))]
            if duplicate:
                groups.append((capture(2), capture(2) + "~DUPLICATE_2"))
            for index, (logical, endpoint) in enumerate(groups):
                site = locations.get(endpoint, "FF_X26_Y32_N56")
                match = audit.SHARED_HIP_CAPTURE.fullmatch(logical)
                ports = [f"rx_st_err[{lane}]" for lane in range(4)] if logical == audit.HIP_RX_ERROR else ["dl_up"]
                if match:
                    ports = [f"rx_st_data[{255 if wrong_port else match[1]}]"]
                if logical == audit.SHARED_HIP_EOP:
                    ports = ["rx_st_sop[0]" if wrong_eop_port else "rx_st_eop[0]"]
                for corner_index, corner in enumerate(sorted(audit.CORNERS)):
                    for check in ("setup", "hold"):
                        if missing_corner and index == 0 and corner_index == 0 and check == "hold":
                            continue
                        report = f"{corner_index}-{index}-{check}.rpt"
                        (reports / report).write_text(detail(endpoint, check, site, ports))
                        rows.append("\t".join((report, corner, check, logical, endpoint, str(len(ports)), LAUNCH, LATCH)))
            (reports / "captures.tsv").write_text("\n".join(rows) + "\n")
            failures = "corner\tcheck\tslack_ns\tsource\ttarget\n"
            if negative:
                failures += f"Slow 900mV 0C Model\tsetup\t-0.029\t{SOURCE}\t{HARD}~pld_clk.reg|currentspeed_r[1]\n"
            (reports / "failing.tsv").write_text(failures)

        with patch.object(audit, "timequest", timequest):
            return audit.hip_audit("portable fixture", self.root, output)

    def test_all_corners_and_exact_ports(self):
        passed, result = self.check_reports()
        self.assertTrue(passed)
        self.assertEqual(len(result["pcie_shared_data_capture_bindings"]), 40)
        self.assertTrue(all(len(paths) == 8 for paths in result["hip_paths"].values()))

    def test_replica_preserved_and_qualification_fails(self):
        passed, result = self.check_reports(duplicate=True, negative=True)
        self.assertFalse(passed)
        self.assertFalse(result["pcie_shared_data_capture_bindings"][capture(2)])
        self.assertIn(capture(2) + "~DUPLICATE_2", result["hip_paths"])
        self.assertIn("currentspeed_r", result["hip_failures"][0]["target"])

    def test_incorrect_data_bit_fails(self):
        with self.assertRaisesRegex(ValueError, "wrong physical HIP data bit"):
            self.check_reports(wrong_port=True)

    def test_missing_corner_fails(self):
        with self.assertRaisesRegex(ValueError, "incomplete direct HIP setup and hold coverage"):
            self.check_reports(missing_corner=True)

    def test_unoptimized_bit_fails_even_outside_named_inventory(self):
        self.lines.remove(audit.hip_optimization(capture(255)))
        self.seal()
        with self.assertRaisesRegex(ValueError, "missing or duplicate HIP optimization"):
            audit.hip_settings(self.root)

    def test_stale_raw_assignment_fails(self):
        self.lines.append(audit.hip_optimization(OLD_DATA))
        self.seal()
        with self.assertRaisesRegex(ValueError, "retired per-consumer HIP data capture"):
            audit.hip_settings(self.root)

    def test_colliding_site_fails(self):
        self.lines.append(place("other|registered", "FF_X17_Y20_N32"))
        self.seal()
        with self.assertRaisesRegex(ValueError, "site is unbound or collides"):
            audit.hip_settings(self.root)

    def test_changed_sealed_target_inventory_fails(self):
        self.seal()
        self.evidence["capture_targets"].pop()
        (self.root / "preparation.json").write_text(json.dumps(self.preparation))
        with self.assertRaisesRegex(ValueError, "do not bind the fitted QSF"):
            audit.hip_settings(self.root)

    def test_legacy_fixed_default(self):
        self.lines = [place(LINK, "FF_X14_Y21_N32"), place(OLD_DATA, "FF_X17_Y20_N32")]
        self.seal(legacy=True)
        self.assertEqual(audit.hip_settings(self.root), ({LINK: "FF_X14_Y21_N32", OLD_DATA: "FF_X17_Y20_N32"}, []))

    def add_shared_eop(self):
        site = "FF_X11_Y19_N8"
        eop = audit.SHARED_HIP_EOP
        self.lines.extend((place(eop, site), audit.hip_optimization(eop)))
        self.evidence["fixed_shared_eop"] = {"site": site, "control_endpoint": audit.HIP_RX_EOP,
                                             "control_hard_port": "rx_st_eop[0]", "control_minimum_ns": 0.409}

    def test_shared_eop_transferred_location_and_port(self):
        self.add_shared_eop()
        passed, result = self.check_reports()
        self.assertTrue(passed)
        self.assertTrue(result["pcie_shared_eop_capture_binding"])
        self.assertEqual(len(result["hip_paths"][audit.SHARED_HIP_EOP]), 8)

    def test_incorrect_eop_port_fails(self):
        self.add_shared_eop()
        with self.assertRaisesRegex(ValueError, "wrong physical HIP EOP port"):
            self.check_reports(wrong_eop_port=True)

    def test_stale_eop_assignment_fails(self):
        self.add_shared_eop()
        self.lines.append(audit.hip_optimization(audit.HIP_RX_EOP))
        self.seal()
        with self.assertRaisesRegex(ValueError, "previous capture assignment differs"):
            audit.hip_settings(self.root)


if __name__ == "__main__":
    unittest.main()
