#!/usr/bin/env python3
"""Seal the q116 inverse DCT and memory-side timing cuts with a fit-only HIP retune."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path

import stage_p1_q116_idct as idct
from stage_p1_q116_coeff_timing import COMBINED, PARENT, TRANSPORT_STAGE
from stage_p1_wide_av1 import canonical, paired_sources, sha, write_profile
from stage_q116_physical_transport import campaign, checked_command, hip_overlay


def checked_transport(model, response_path, readback_path):
    transport = run_path(str(TRANSPORT_STAGE))
    changes, proofs = {}, {}
    for name, path in (("response", response_path), ("readback", readback_path)):
        patch = transport[f"{name}_sources"](model)
        proof = json.loads(path.read_text())
        if proof["physical_hardware"] or proof["routed_timing"] or proof["candidate_sha256"] != {
            target: sha(data) for target, data in patch.items()
        }:
            raise ValueError(f"the Bank A {name} replay differs from the staged sources")
        changes.update(patch)
        proofs[name] = sha(path.read_bytes())
    return changes, proofs


def stage(root, output, response_path, readback_path, command_path, *, narrow_from=None):
    control, preparation, verify, original, signoff, named, timing = campaign(root)
    if original["parent"] != PARENT:
        raise ValueError("the combined q116 parent does not bind the exact coefficient oracle")
    model, fit = control / "model-project", control / "fit-project"
    changes, proofs = checked_transport(model, response_path, readback_path)
    if checked_transport(fit, response_path, readback_path) != (changes, proofs):
        raise ValueError("the Bank A transport changes differ across decks")
    commands, command = checked_command(control, timing, command_path)
    changes.update(commands)
    proofs["command_capture"] = command["directed_test_sha256"]
    inverse = idct.sources(fit)
    if idct.sources(model) != inverse:
        raise ValueError("the q116 inverse DCT differs across decks")
    narrow_evidence = None
    if narrow_from is not None:
        from stage_q116_idct_narrow import DATA_BITS, WEIGHT_BITS, proof, sources

        narrow_base, _, _ = paired_sources(narrow_from)
        wide_model, wide_fit = narrow_from / "model-project", narrow_from / "fit-project"
        if {name: (wide_model / name).read_bytes() for name in inverse} != inverse:
            raise ValueError("the narrower variant must start from the staged wide inverse DCT")
        narrow = sources(wide_fit)
        if sources(wide_model) != narrow:
            raise ValueError("the narrowed inverse DCT differs across decks")
        inverse.update(narrow)
        narrow_evidence = {"control_base_id": narrow_base, "data_bits": DATA_BITS, "weight_bits": WEIGHT_BITS,
                           "width_proof_sha256": sha(canonical(proof(wide_model)))}
    changes.update(inverse)
    qsf, hip = hip_overlay(control, signoff, named)

    linux = control / "linux-module"
    host = {name: (linux / name).read_bytes() for name in original["linux_source_sha256"]}
    spec = original["firmware"]
    firmware = (linux / spec["name"]).read_bytes()
    if ({name: sha(data) for name, data in host.items()} != original["linux_source_sha256"] or
            sha(firmware) != spec["sha256"] or len(firmware) != spec["bytes"]):
        raise ValueError("the q116 Linux paired source or firmware differs")
    identity = {**original, "parent": COMBINED, "coefficient_oracle_parent": PARENT,
                "scope": "P1 q116 interleaved inverse DCT and Bank A and HIP timing cuts",
                "inverse_transform": idct.PROFILE, "transport_test_receipts_sha256": proofs,
                "hip_fit_evidence": hip, "fit_qsf_sha256": sha(qsf),
                "rtl_changes_sha256": {**original["rtl_changes_sha256"],
                                       **{name: sha(data) for name, data in changes.items()}}}
    if narrow_evidence is not None:
        identity["idct_multiplier_width"] = narrow_evidence
    return write_profile(control, output, preparation, verify, identity, changes, host, firmware, fit_qsf=qsf)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("campaign", "output", "response", "readback", "command"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--narrow-from", type=lambda value: Path(value).resolve(),
                        help="paired wide IDCT candidate for the proof-gated 17 by 14 bit DSP variant")
    args = parser.parse_args()
    print(stage(args.campaign, args.output, args.response, args.readback, args.command,
                narrow_from=args.narrow_from)["base_id"])
