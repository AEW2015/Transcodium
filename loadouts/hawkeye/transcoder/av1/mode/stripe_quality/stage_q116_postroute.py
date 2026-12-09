#!/usr/bin/env python3
"""Pair the four timing cuts measured from the packed q116 fit."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import sys

from replay_wide_av1_transport import HAWKEYE
from stage_p1_q116_coeff_timing import PACKED_TRANSFORMS
from stage_p1_wide_av1 import DECKS, HERE, canonical, paired_sources, sha, verified_linux_inputs, write_profile
from stage_q116_h2c_completion_capture import H2C, candidate as h2c_capture
from stage_q116_quantizer_pipeline import QUANTIZER, sources as quantizer_sources
from stage_q116_scan_best_key import SCAN, sources as scan_sources


EMIF = "prepared/emif/hawkeye_codec_emif.sv"
EMIF_SHA = "97c47749b9440ce964ca45df105304c1696ff67f692956c06dd24fe4bf3a9d24"
P4 = HAWKEYE / "tests/prores-lt-functional/p4-address"
RECEIPTS = {
    "quantizer": HERE / "p1-q116-quantizer-pipeline-directed.json",
    "scan": HERE / "p1-q116-scan-best-key-model-result.json",
    "h2c": HERE / "p1-q116-h2c-completion-capture-directed.json",
    "hmc": P4 / "c8-hmc-registered-launch-directed.json",
}


def checked_sources(project, proof):
    quantizer, scan = quantizer_sources(project), scan_sources(project)
    h2c = h2c_capture((project / H2C).read_bytes())
    if (sha(quantizer[QUANTIZER]) != proof["quantizer"]["candidate_sha256"] or
            proof["quantizer"]["coefficients"] != 65536 or sha(scan[SCAN]) != proof["scan"]["candidate_scan_sha256"] or
            proof["scan"]["control_base_id"] != PACKED_TRANSFORMS or
            sha(h2c) != proof["h2c"]["candidate_sha256"] or proof["h2c"]["parent_base_id"] != PACKED_TRANSFORMS):
        raise ValueError("the quantizer, scan or H2C RTL differs from its directed proof")
    original = (project / EMIF).read_bytes()
    if sha(original) != EMIF_SHA or sha((P4 / "hawkeye_emif_registered_launch.sv").read_bytes()) != proof["hmc"]["launch_rtl_sha256"]:
        raise ValueError("the P1 EMIF wrapper or the tested HMC launch differs")
    old_path = sys.path[:]
    try:
        sys.path.insert(0, str(P4))
        launch = run_path(str(P4 / "stage_c8_hmc_registered_launch.py"))["registered_launch"](original)
    finally:
        sys.path[:] = old_path
    return {**quantizer, **scan, H2C: h2c, EMIF: launch}


def stage(control, output):
    parent, preparation, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    current = profile["source_identity"]
    if (parent != PACKED_TRANSFORMS or profile["base_id"] != parent or sha(canonical(current)) != parent or
            any(profile["preparation_sha256"][name] != sha((control / name / "preparation.json").read_bytes())
                for name in DECKS)):
        raise ValueError("expected the exact fitted packed q116 source pair")
    receipts = {name: path.read_bytes() for name, path in RECEIPTS.items()}
    proof = {name: json.loads(data) for name, data in receipts.items()}
    if any(value["physical_hardware"] for value in proof.values()):
        raise ValueError("expected directed source receipts for the new boundaries")
    changes = checked_sources(control / "fit-project", proof)
    if changes != checked_sources(control / "model-project", proof):
        raise ValueError("the selected P1 changes differ across the fit and model decks")
    host, firmware = verified_linux_inputs(control, current)
    identity = {**current, "parent": parent, "scope": "P1 q116 quantizer, scan, H2C header and HMC command timing cuts",
                "quantizer_pipeline": "registered-product-and-rounding",
                "coefficient_scan_best_key": "lane-winner-with-diagonal-key",
                "component_receipts_sha256": {**current["component_receipts_sha256"],
                                              **{name: sha(data) for name, data in receipts.items()}},
                "rtl_changes_sha256": {**current["rtl_changes_sha256"],
                                       **{name: sha(data) for name, data in changes.items()}}}
    result = write_profile(control, output, preparation, verify, identity, changes, host, firmware)
    return result["base_id"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.control, args.output))
