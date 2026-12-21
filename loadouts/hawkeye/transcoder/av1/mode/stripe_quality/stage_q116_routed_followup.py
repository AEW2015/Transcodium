#!/usr/bin/env python3
"""Pair the checked q116 codec, Bank A PHY, and optional HIP timing changes."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_p1_q116_coeff_timing import NARROW_IDCT, PARENT
from stage_p1_wide_av1 import DECKS, HERE, QSF, canonical, paired_sources, sha, verified_linux_inputs, write_profile
from stage_q116_fdct_18x15 import MULTIPLIER, WIDTH_RTL_RECEIPT
from stage_q116_fdct_timing import PROFILE as FORWARD_PROFILE, sources as forward_sources
from stage_q116_local_context import DIAGONALS, context_changes
from stage_q116_shared_hip_rx import sources as shared_sources


def checked_forward_width(paired, result, parent, forward_proof, expected_sources):
    base, preparations, _ = paired_sources(paired)
    profile = json.loads((paired / "profile.json").read_text())
    metadata = profile["source_identity"]["fdct_multiplier_width"]
    proof = json.loads(result)
    rtl = json.loads(WIDTH_RTL_RECEIPT.read_text())
    measured = proof["mixer"]
    baseline = forward_proof["hard_mixer"]
    hashes = rtl["candidate_sources_sha256"]
    sources = {name: (paired / "fit-project" / name).read_bytes() for name in hashes}
    if (profile["base_id"] != base or sha(canonical(profile["source_identity"])) != base or
            profile["source_identity"]["parent"] != parent or base != proof["base_id"] or
            proof["source_parent"] != parent or proof["physical_hardware"] or proof["routed_timing"] or
            proof["multiplier"] != metadata or any(metadata[key] != value for key, value in MULTIPLIER.items()) or
            metadata["directed_replay_sha256"] != sha(WIDTH_RTL_RECEIPT.read_bytes()) or
            metadata["interval_proof_sha256"] != rtl["width_proof_sha256"] or
            proof["proved_source_sha256"] != hashes or expected_sources.keys() - sources.keys() or
            any(sha(data) != hashes[name] or any(preparations[deck]["direct_files"].get(name) != hashes[name]
                                                for deck in DECKS) for name, data in sources.items()) or
            any(measured["source_overrides_sha256"].get(name) != value for name, value in hashes.items()) or
            any(measured[key] != baseline[key] for key in ("capture_sha256", "stock_i420_sha256", "packets"))):
        raise ValueError("the forward 18×15 sources differ from the paired and hard-mixer proofs")
    return sources, metadata


def stage(control, phy_overlay, output, *, forward_width=None, shared_hip_signoff=None):
    parent, preparation, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    current = profile["source_identity"]
    if (parent != NARROW_IDCT or profile["base_id"] != parent or sha(canonical(current)) != parent or
            any(profile["preparation_sha256"][name] != sha((control / name / "preparation.json").read_bytes())
                for name in DECKS)):
        raise ValueError("expected the exact narrow q116 fit and model pair")
    fit, model = control / "fit-project", control / "model-project"
    forward = forward_sources(fit)
    forward_receipt = (HERE / "p1-q116-fdct-timing-model-result.json").read_bytes()
    forward_proof = json.loads(forward_receipt)
    if (forward != forward_sources(model) or forward_proof["source_parent"] != parent or
            not forward_proof["same_four_mixer_cycles_and_bytes_as_narrow_baseline"] or
            forward_proof["directed"]["candidate_sources_sha256"] != {name: sha(data) for name, data in forward.items()}):
        raise ValueError("the forward RTL differs from the validated stage and mixed-picture test")
    context, context_proof_sha = context_changes(fit)
    context_receipt = (HERE / "p1-q116-local-context-model-result.json").read_bytes()
    context_proof = json.loads(context_receipt)
    if (context_changes(model) != (context, context_proof_sha) or
            context_proof["source_identity"]["parent"] != parent or
            context_proof["mixer"]["cycles_inside_32_hz"] < 0 or
            any(context_proof["source_identity"]["rtl_changes_sha256"].get(name) != sha(data)
                for name, data in context.items()) or forward.keys() & context.keys()):
        raise ValueError("the local context RTL differs from the checked mixer candidate")
    phy_receipt = (phy_overlay / "result.json").read_bytes()
    phy = json.loads(phy_receipt)
    qsf = (phy_overlay / QSF).read_bytes()
    if (phy["parent_base_id"] != parent or phy["fit_qsf_sha256"] != sha(qsf) or
            phy["control"]["setup_slack_ns"] >= 0 or phy["donor"]["setup_slack_ns"] <= 0 or
            phy["location_assignment"].encode() not in qsf.splitlines()):
        raise ValueError("the measured PHY placement does not bind the replacement fit QSF")

    components = {"forward": sha(forward_receipt), "context": sha(context_receipt), "phy": sha(phy_receipt)}
    options = {}
    if forward_width:
        pair, receipt_path = forward_width
        receipt = receipt_path.read_bytes()
        forward, metadata = checked_forward_width(pair, receipt, parent, forward_proof, forward)
        options["fdct_multiplier_width"] = metadata
        components["forward_18x15"] = sha(receipt)
    changes = {**forward, **context}
    hip = {**current["hip_fit_evidence"], "fit_qsf_sha256": sha(qsf)}
    if shared_hip_signoff:
        from stage_q116_shared_hip_rx import hip_overlay

        shared = shared_sources(fit)
        receipt = (HERE / "p1-q116-shared-hip-rx-directed.json").read_bytes()
        directed = json.loads(receipt)
        if (shared != shared_sources(model) or shared.keys() & changes.keys() or
                directed["parent_base_id"] != parent or directed["physical_hardware"] or
                directed["candidate_source_sha256"] != {name: sha(data) for name, data in shared.items()}):
            raise ValueError("the shared HIP receive sources differ from the directed proof")
        qsf, hip = hip_overlay(control, shared_hip_signoff, fit_qsf=qsf)
        options["shared_hip_receive"] = "one-256-bit-hip-data-capture"
        components["shared_hip"] = sha(receipt)
        changes.update(shared)
    host, firmware = verified_linux_inputs(control, current)
    identity = {**current, **options, "parent": parent, "coefficient_oracle_parent": PARENT,
                "scope": "P1 q116 forward DCT, diagonal context memory and measured Bank A PHY placement",
                "forward_transform": FORWARD_PROFILE, "coefficient_context_diagonals": DIAGONALS,
                "context_differential_sha256": context_proof_sha, "fit_qsf_sha256": sha(qsf),
                "hip_fit_evidence": hip,
                "p1_phy_reset_placement": phy,
                "component_receipts_sha256": components,
                "rtl_changes_sha256": {**current["rtl_changes_sha256"],
                                       **{name: sha(data) for name, data in changes.items()}}}
    return write_profile(control, output, preparation, verify, identity, changes, host, firmware, fit_qsf=qsf)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("control", "phy_overlay", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--forward-width", nargs=2, type=lambda value: Path(value).resolve(),
                        metavar=("PAIR", "MIXER_RECEIPT"))
    parser.add_argument("--shared-hip-signoff", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    print(stage(args.control, args.phy_overlay, args.output, forward_width=args.forward_width,
                shared_hip_signoff=args.shared_hip_signoff)["base_id"])
