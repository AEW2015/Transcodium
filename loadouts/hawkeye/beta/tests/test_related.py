"""Small synthetic routes for the Trial 111 related-clock evidence checker."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"))
from check_related import CORNERS, PENDING, PHASES, READ_RETURN, SOURCE, check_pinned, inspect_related


class RelatedTiming(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root/"related").mkdir()
        self.table = self.root/"related/transfers.tsv"
        self.log = self.root/"related.log"

    def write_fixture(self, hold="0.120", missing=None):
        lines=["corner\tgroup\tcheck\tslack_ns\tsource\tsource_site\tcapture\tcapture_site"]
        log=[]
        for corner in sorted(CORNERS-{missing}):
            for group in sorted(PHASES|{"launch-in","out-"+PENDING}):
                for kind in ("setup","hold"):
                    sites = {"end-"+group:"FF_X1_Y1_N2"}
                    slack = "0.210"
                    if group=="a-l_1":
                        sites = READ_RETURN
                        if kind=="hold" and corner=="Fast 900mV 0C Model":
                            slack=hold
                    elif group=="launch-in":
                        sites={PENDING:"FF_X1_Y1_N4"}
                    failures = len(sites) if float(slack)<0 else 0
                    log.append(f"RELATED {corner} {group} {kind} {len(sites)} {slack} {failures}")
                    src,location = ((PENDING,"FF_X1_Y1_N4") if group.startswith("out-")
                                    else (SOURCE,"IO12LANE_X78_Y87_N0"))
                    for node,site in sites.items():
                        lines.append("\t".join([corner,group,kind,slack,src,location,node,site]))
        self.log.write_text("\n".join(log+["Quartus Prime Timing Analyzer was successful. 0 errors"]))
        self.table.write_text("\n".join(lines)+"\n")

    def test_complete_and_failed_margins(self):
        self.write_fixture()
        check_pinned(inspect_related(self.root))
        for margin in ("-0.005","0.000"):
            with self.subTest(hold=margin), self.assertRaises(ValueError):
                self.write_fixture(hold=margin)
                check_pinned(inspect_related(self.root))

    def test_incomplete_and_duplicate_coverage(self):
        self.write_fixture(missing="Fast 900mV 0C Model")
        with self.assertRaisesRegex(ValueError,"panel inventory"):
            inspect_related(self.root)
        self.write_fixture()
        text=self.table.read_text()
        self.table.write_text(text+text.splitlines()[1]+"\n")
        with self.assertRaisesRegex(ValueError,"duplicate transfer"):
            inspect_related(self.root)
        self.table.write_text(text.replace(SOURCE,"different lane"))
        with self.assertRaisesRegex(ValueError,"lane mapping"):
            inspect_related(self.root)

    def test_changed_site_or_logged_minimum(self):
        self.write_fixture()
        self.table.write_text(self.table.read_text().replace(next(iter(READ_RETURN.values())),"FF_X2_Y1_N2"))
        with self.assertRaisesRegex(ValueError,"slack or site"):
            check_pinned(inspect_related(self.root))
        self.write_fixture()
        self.log.write_text(self.log.read_text().replace("0.120","0.118"))
        with self.assertRaisesRegex(ValueError,"summary mismatch"):
            inspect_related(self.root)
