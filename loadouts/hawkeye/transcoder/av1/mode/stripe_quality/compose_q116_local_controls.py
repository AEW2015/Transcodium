#!/usr/bin/env python3
"""Combine the independently replayed packet, Bank A and receive timing cuts."""

from argparse import ArgumentParser
import json
from pathlib import Path

import stage_q116_bank_a_native_release as bank_reset
import stage_q116_bank_a_readback as readback
import stage_q116_registered_packet_start as packet
import stage_q116_shared_bar0 as bar0
import stage_q116_shared_eop as receive
from stage_p1_wide_av1 import DECKS, HERE, QSF, canonical, paired_sources, sha
from stage_p1_wide_av1 import verified_linux_inputs, write_profile
from stage_q116_local_fences import local_fence_oracle_matches
from stage_q116_shared_hip_rx import assignment, stable_qsf


PACKET_PROOF = HERE / "p1-q116-registered-packet-start-six-model.json"
RECEIVE_PROOF = HERE / "p1-q116-e049-shared-eop-directed.json"
BAR_PROOF = HERE / "p1-q116-e049-shared-bar0-directed.json"
COMPOSED_PROOF = HERE / "p1-q116-local-control-composition-six-model.json"
OLD_EOP = "pcie|application|rx_eop_q"
OLD_BAR0 = "pcie|application|bar0_q"
SHARED_BAR0 = "pcie|shared_rx_capture.bar0_q"
SPEED = "pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|currentspeed_r[1]"
COVERAGE = {(f"{speed} 900mV {temperature}C Model", check) for speed in ("Fast", "Slow")
            for temperature in (0, 100) for check in ("setup", "hold")}


def local_controls_oracle_matches(identity):
    if identity.get("parent") != receive.BASE or "local_control_receipts_sha256" not in identity:
        return False
    proof = json.loads(COMPOSED_PROOF.read_bytes())
    return (proof["base_id"] == sha(canonical(identity)) and proof["parent_base_id"] == receive.BASE and
            proof["physical_hardware"] is False and proof["frames"] == 6 and proof["misses_50ms"] == 0 and
            proof["capture_sha256"] == identity["av1_sequence_header"]["camera_six_capture_sha256"] and
            proof["independent_control_receipts_sha256"] == identity["local_control_receipts_sha256"])


def fit_overlay(fit_qsf, identity, named, routed):
    stable = stable_qsf(fit_qsf)
    if sha(stable) != identity["fit_qsf_sha256"]:
        raise ValueError("expected the stable fitted e049 QSF")
    cases = named["hip_paths"][OLD_EOP]
    sites = {row["physical_site"] for row in cases}
    if (not named["pcie_capture_bindings"][OLD_EOP] or len(sites) != 1 or len(cases) != len(COVERAGE) or
            {(row["corner"], row["check"]) for row in cases} != COVERAGE or
            any(row["ports"] != ["rx_st_eop[0]"] or row["minimum_ns"] <= 0 for row in cases)):
        raise ValueError("the existing EOP location lacks exact four-corner positive timing on the same HIP output")
    site, = sites
    lines = stable.decode().splitlines()
    previous = f"set_location_assignment {site} -to {{{OLD_EOP}}}"
    new = f"set_location_assignment {site} -to {{{receive.TARGET}}}"
    if (lines.count(previous) != 1 or lines.count(assignment(OLD_EOP)) != 1 or
            any(target in line for target in (receive.TARGET, OLD_BAR0, SHARED_BAR0, SPEED) for line in lines)):
        raise ValueError("an EOP, BAR0 or link speed placement assignment changed before this overlay")
    observed = {row["target"] for row in routed["hip_failures"] if row["check"] == "setup" and float(row["slack_ns"]) < 0}
    if observed != {OLD_BAR0, SPEED, receive.OLD, receive.OLD + "~DUPLICATE"}:
        raise ValueError("expected the exact e049 direct HIP residual endpoints")
    lines[lines.index(previous)] = new
    lines[lines.index(assignment(OLD_EOP))] = assignment(receive.TARGET)
    lines.extend(("", "# Periphery placement for the measured direct HIP qualifier and speed residuals.",
                  assignment(SHARED_BAR0), assignment(SPEED)))
    result = ("\n".join(lines) + "\n").encode()
    evidence = {**identity["hip_fit_evidence"], "fit_qsf_sha256": sha(result),
                "fixed_shared_eop": {"site": site, "control_endpoint": OLD_EOP, "control_hard_port": "rx_st_eop[0]",
                                     "control_minimum_ns": min(row["minimum_ns"] for row in cases),
                                     "control_bound_audit_sha256": routed["bound_audit_sha256"]}}
    return result, evidence


def sources(project):
    eop = receive.sources(project)
    proof = json.loads(RECEIVE_PROOF.read_bytes())
    if (proof["parent_base_id"] != receive.BASE or proof["physical_hardware"] or
            proof["candidate_source_sha256"] != {name: sha(data) for name, data in eop.items()}):
        raise ValueError("the shared EOP sources differ from the cycle-equivalence replay")
    shared = bar0.sources(project, with_eop=True)
    combined = json.loads(BAR_PROOF.read_bytes())
    if (combined["parent_base_id"] != receive.BASE or combined["physical_hardware"] or
            combined["combined_source_sha256"] != {name: sha(data) for name, data in shared.items()}):
        raise ValueError("the combined EOP and BAR0 sources differ from the cycle-equivalence replay")
    changes = {}
    for leaf in ({packet.SOURCE: packet.register_start((project / packet.SOURCE).read_bytes())},
                 bank_reset.checked_candidate((project / bank_reset.EMIF).read_bytes()),
                 readback.checked_candidate((project / readback.BATCH).read_bytes()), shared):
        if leaf.keys() & changes.keys():
            raise ValueError("the independently tested source changes overlap")
        changes.update(leaf)
    return changes


def stage(campaign, output):
    control = campaign / "paired"
    base, preparations, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_bytes())
    identity = profile["source_identity"]
    routed = json.loads(packet.FIT_RECEIPT.read_bytes())
    packet_proof = json.loads(PACKET_PROOF.read_bytes())
    donor_bytes = (campaign / "signoff/p1/bound-audit.json").read_bytes()
    prep_seals = {kind: sha((control / kind / "preparation.json").read_bytes()) for kind in DECKS}
    if (base != receive.BASE or base != profile["base_id"] or base != sha(canonical(identity)) or
            not local_fence_oracle_matches(identity) or profile["preparation_sha256"] != prep_seals or
            routed["base_id"] != base or routed["fit_preparation_sha256"] != prep_seals["fit-project"] or
            routed["bound_audit_sha256"] != sha(donor_bytes) or packet_proof["parent_base_id"] != base or
            packet_proof["packet_start_fit_receipt_sha256"] != sha(packet.FIT_RECEIPT.read_bytes()) or
            packet_proof["physical_hardware"] or packet_proof["frame_count"] != 6 or packet_proof["misses_50ms"] != 0):
        raise ValueError("expected the source-bound e049 fit, named audit and linked packet-start evidence")
    fit, model = (control / kind for kind in DECKS)
    changes = sources(model)
    if sources(fit) != changes:
        raise ValueError("the independent timing changes differ between fit and model")
    qsf, eop_evidence = fit_overlay((fit / QSF).read_bytes(), identity, json.loads(donor_bytes), routed)
    host, firmware = verified_linux_inputs(control, identity)
    proof_paths = (packet.FIT_RECEIPT, packet.MODEL_RECEIPT, PACKET_PROOF,
                   bank_reset.RECEIPT, readback.RECEIPT, RECEIVE_PROOF, BAR_PROOF)
    result_identity = {**identity, "parent": base, "scope": "P1 q116 local packet, verification and HIP controls",
                       "fit_qsf_sha256": sha(qsf), "hip_fit_evidence": eop_evidence,
                       "hip_status_optimized_targets": [*identity["hip_status_optimized_targets"], SPEED],
                       "local_control_receipts_sha256": {path.name: sha(path.read_bytes()) for path in proof_paths},
                       "rtl_changes_sha256": {**identity["rtl_changes_sha256"],
                                              **{name: sha(data) for name, data in changes.items()}}}
    return write_profile(control, output, preparations, verify, result_identity, changes, host, firmware, fit_qsf=qsf)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.campaign, args.output)["base_id"])
