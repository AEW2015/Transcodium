"""Rebuild control.json from local historical route artifacts and test the parser."""
import os
from pathlib import Path
import json
import audit

Q = Path(os.environ.get("FPV_QUAD", Path.home()/
    "Transcodium-Lattice-AV1-AV2/loadouts/lattice-av1-av2/bench/certuspro/pcie_av1/build/av1-prototypes/quad"))
resident = Q/"r7s8"
z = Q/"ladder/r16z-s5"
extra = Q/"ladder/round16/fifo/runs/cdc-r16z-s5"
for path, checksum in (
    (resident/"routed.twr", "d9477ccf1bc03ae3121427eee62f22562a264861af1df72e218b196a817bf840"),
    (z/"routed.twr", "2694c13563cd20d545f1441844def5f5026adf6456fd4cf156aa166dca3d2b7d"),
    (extra/"uncoveredConn.log", "67d777376ea37129c5be148431e82cdb2597598cf0c5c3df1f23e698c9e818a3")):
    assert audit.sha(path) == checksum, path
def inputs(d):
    return {Path(n).name:h for h, n in (line.split() for line in (d/"inputs.sha256").read_text().splitlines())}

r7 = inputs(resident)
r16 = inputs(z)
common = ["board_top.sv", "bridge.pdc", "bridge_top.sv", "pll_250.sv", "pcie_ep.sv", "result_cdc.sv"]
assert all(r7[k] == r16[k] for k in common)
inherited = common + ["stream_cdc.sv", "pilot_cdc.sv", "lpc7_encode.sv", "pilot_packets.sv", "pilot_spool.sv"]
sdc, uc = audit.sections((resident/"routed.twr").read_text())
control = dict(sdc=sdc, unconstrained=uc, uncovered_connections=sorted(
    audit.normalized(x) for x in (extra/"uncoveredConn.log").read_text().splitlines() if x.strip()),
    inherited={k:r16[k] for k in inherited}, r16z_dma=r16["dma_bench_wide.sv"],
    resident_matching_files=common, r7s8_sha256=audit.sha(resident/"routed.twr"),
    r16z_sha256=audit.sha(z/"routed.twr"), r16z_uncovered_sha256=audit.sha(extra/"uncoveredConn.log"))
issues = []
for case in [resident/"routed.twr", z/"routed.twr", extra/"ledger.twr"]:
    text = case.read_text()
    result = audit.timing(text, control, issues)
    assert not issues, issues
    print(case.name, result["constraint_coverage_pct"], [c["listed_control_pins"] for c in result["corners"].values()])
audit.dump_info(extra, (extra/"ledger.log").read_text(), result["constraint_coverage_pct"], control, issues)
assert not issues, issues
for old, new in [("3.85\n", "3.88\n"), ("Timing Errors: 0 endpoints", "Timing Errors: 1 endpoints"),
                 ("application/wide.lmmi_reset.ff_inst/LSR", "application/wide.unreviewed/LSR")]:
    text = (resident/"routed.twr").read_text().replace(old,new,1)
    issues = []
    audit.timing(text, control, issues)
    assert issues, old
path=audit.HERE/"control.json"
payload=json.dumps(control,indent=2)+"\n"
if not path.exists() or path.read_text()!=payload:
    path.write_text(payload)
