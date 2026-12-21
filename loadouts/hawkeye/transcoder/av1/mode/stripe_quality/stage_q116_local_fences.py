#!/usr/bin/env python3
"""Stage the a43436 scaler, DDR return, and H2C paths for the next fit."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import sys

from replay_wide_av1_transport import HAWKEYE
from stage_p1_wide_av1 import DECKS, HERE, QSF, canonical, paired_sources, sha, verified_linux_inputs, write_profile
from stage_q116_fence_row_slots import sources as writer_sources
from stage_q116_h2c_reject import BASE, H2C, candidate as staged_reject
from stage_q116_shared_hip_rx import assignment, stable_qsf


P1_TEST = HAWKEYE / "tests/prores-lt-functional/p1-readback"
P4_TEST = HAWKEYE / "tests/prores-lt-functional/p4-address"
READ_WINDOW = "prepared/emif/hawkeye_emif_read_window.sv"
WRITER_PROOF = HERE / "p1-q116-fence-row-slots-model-result.json"
REJECT_PROOF = HERE / "p1-q116-h2c-reject-directed.json"
RETURN_PROOF = P1_TEST / "read-window-storage-directed.json"
ROUTE = HERE / "p1-q116-level41-high-routed-result.json"
RECEIPTS = (WRITER_PROOF, REJECT_PROOF, RETURN_PROOF, ROUTE)
HIP_STATUS = re.compile(r"pcie\|endpoint\|native_hip\|altpcie_a10_hip_pipen1b\|(?:ltssmstate_r\[[0-4]\]|currentspeed_r\[0\])")


def local_fence_oracle_matches(identity):
    if identity["parent"] != BASE or "local_fence_receipts_sha256" not in identity:
        return False
    receipts = {path.name: path.read_bytes() for path in RECEIPTS}
    if identity["local_fence_receipts_sha256"] != {name: sha(data) for name, data in receipts.items()}:
        return False
    writer = json.loads(receipts[WRITER_PROOF.name])
    reject = json.loads(receipts[REJECT_PROOF.name])
    window = json.loads(receipts[RETURN_PROOF.name])
    expected = {**writer["candidate_sources_sha256"], H2C: reject["candidate_sha256"], READ_WINDOW: window["candidate_sha256"]}
    return all(identity["rtl_changes_sha256"].get(name) == pin for name, pin in expected.items())


def return_source(project):
    old_path = sys.path[:]
    try:
        sys.path[0:0] = [str(P1_TEST), str(P4_TEST)]
        verify = run_path(str(P1_TEST / "stage_read_window_storage.py"))["checked_sources"]
        changed = verify((project / READ_WINDOW).read_bytes())
    finally:
        sys.path[:] = old_path
    if changed.keys() != {READ_WINDOW}:
        raise ValueError("expected the directed P1 read window leaf")
    return changed


def checked_sources(project, writer_proof, reject_proof):
    writer = writer_sources(project)
    reject = staged_reject((project / H2C).read_bytes())
    if (writer_proof["base_id"] != BASE or writer_proof["physical_hardware"] or
            writer_proof["candidate_sources_sha256"] != {name: sha(data) for name, data in writer.items()} or
            writer_proof["additional_writer_cycles"] != 0 or
            reject_proof["parent_base_id"] != BASE or reject_proof["physical_hardware"] or
            reject_proof["candidate_sha256"] != sha(reject) or reject_proof["faults_retired_one_cycle_later"] != 22):
        raise ValueError("the scaler or H2C source differs from its directed verification")
    return {**writer, H2C: reject, **return_source(project)}


def status_placement(original, routed):
    captures = {row["target"] for row in routed if row["check"] == "setup" and float(row["slack_ns"]) < 0
                and HIP_STATUS.fullmatch(row["target"])}
    if len(captures) != len(routed) or not captures:
        raise ValueError("expected the measured direct HIP status captures")
    settings = [assignment(name) for name in sorted(captures)]
    qsf = stable_qsf(original).decode()
    if any(setting in qsf.splitlines() for setting in settings):
        raise ValueError("a measured HIP status capture already has a placement setting")
    return (qsf + "\n# Periphery placement for the measured direct HIP status captures.\n" +
            "\n".join(settings) + "\n").encode(), sorted(captures)


def stage(control, output):
    parent, preparations, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    current = profile["source_identity"]
    if (parent != BASE or profile["base_id"] != parent or sha(canonical(current)) != parent or
            profile["preparation_sha256"] != {kind: sha((control / kind / "preparation.json").read_bytes()) for kind in DECKS}):
        raise ValueError("expected the exact a43436 Level 4.1 High fit and model pair")
    receipts = {path.name: path.read_bytes() for path in RECEIPTS}
    route = json.loads(receipts[ROUTE.name])
    if (route["base_id"] != parent or not route["compile_pass"] or
            route["fit_preparation_sha256"] != profile["preparation_sha256"]["fit-project"]):
        raise ValueError("the P1 route receipt differs from the exact fit source")
    writer_proof = json.loads(receipts[WRITER_PROOF.name])
    reject_proof = json.loads(receipts[REJECT_PROOF.name])
    changed = checked_sources(control / "fit-project", writer_proof, reject_proof)
    if changed != checked_sources(control / "model-project", writer_proof, reject_proof):
        raise ValueError("the directed P1 changes differ across fit and model sources")

    qsf, targets = status_placement((control / "fit-project" / QSF).read_bytes(), route["hip_failures"])
    qsf_sha = sha(qsf)
    host, firmware = verified_linux_inputs(control, current)
    identity = {**current, "parent": parent, "scope": "P1 q116 local scaler and receive timing boundaries",
                "fit_qsf_sha256": qsf_sha,
                "hip_fit_evidence": {**current["hip_fit_evidence"], "fit_qsf_sha256": qsf_sha},
                "hip_status_optimized_targets": targets,
                "local_fence_receipts_sha256": {path: sha(data) for path, data in receipts.items()},
                "rtl_changes_sha256": {**current["rtl_changes_sha256"],
                                       **{name: sha(data) for name, data in changed.items()}}}
    result = write_profile(control, output, preparations, verify, identity, changed, host, firmware, fit_qsf=qsf)
    return result["base_id"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.control, args.output))
