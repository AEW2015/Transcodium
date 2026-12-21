#!/usr/bin/env python3
"""Stage a fitter-seed sibling of the exact P1 Bank A calibration deck."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path


HERE = Path(__file__).resolve().parent
BASE = "2eb0e7ac2fe24ae4e31701325dcabab81c9ef28e41ee77a6c9635146174f9cf9"
QSF = "hawkeye_prores_av1_fit.qsf"
CONTROL_SEED = 3
PREPARATIONS = {
    "fit-project": "f31f5357405ffc7a33885cab55af61eb27a527b67e5ed176a6d07150d165bdc0",
    "model-project": "b863d231a7063b652c87089ae4f750ed78c8b6d91aeb8837fe58676fef7dadbc",
}


def digest(data):
    return sha256(data).hexdigest()


def stage(control, output, seed):
    if seed < 1 or seed == CONTROL_SEED:
        raise ValueError("choose a positive fitter seed distinct from the control")
    verify = run_path(str(HERE.parent / "audit_timing.py"))["verify_sources"]
    decks = {}
    for name, expected in PREPARATIONS.items():
        project = control / name
        preparation = (project / "preparation.json").read_bytes()
        if digest(preparation) != expected or verify(project, "p1") != BASE:
            raise ValueError(f"expected the exact P1 calibration {name}")
        manifest = json.loads(preparation)
        sources = {relative: (project / relative).read_bytes() for relative in manifest["direct_files"]}
        qsf = sources[QSF]
        if digest(qsf) != manifest["direct_files"][QSF]:
            # Quartus can append its version stamp to the already audited project.
            qsf = b"".join(line for line in qsf.splitlines(keepends=True)
                           if not line.startswith(b"set_global_assignment -name LAST_QUARTUS_VERSION "))
        sources[QSF] = qsf
        decks[name] = preparation, sources

    fit_preparation, fit_sources = decks["fit-project"]
    manifest = json.loads(fit_preparation)
    control_qsf = fit_sources[QSF]
    fit_qsf, changed = re.subn(rb"^set_global_assignment -name SEED 3$",
                               f"set_global_assignment -name SEED {seed}".encode(), control_qsf, flags=re.M)
    if changed != 1:
        raise ValueError("the sealed fit deck must contain one control seed assignment")
    fit_sources[QSF] = fit_qsf
    manifest["direct_files"][QSF] = digest(fit_qsf)
    candidate_preparation = (json.dumps(manifest, indent=2) + "\n").encode()
    decks["fit-project"] = candidate_preparation, fit_sources

    output.mkdir()
    for name, (preparation, sources) in decks.items():
        project = output / name
        for relative, data in sources.items():
            target = project / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        (project / "preparation.json").write_bytes(preparation)
        if verify(project, "p1") != BASE:
            raise ValueError("the staged P1 project changed its runtime base")

    evidence = {"base_id": BASE, "control_seed": CONTROL_SEED, "seed": seed,
                "control_fit_qsf_sha256": digest(control_qsf), "fit_qsf_sha256": digest(fit_qsf),
                "control_fit_preparation_sha256": digest(fit_preparation),
                "fit_preparation_sha256": digest(candidate_preparation),
                "model_preparation_sha256": PREPARATIONS["model-project"]}
    receipt = output / "placement.json"
    receipt.write_text(json.dumps(evidence, indent=2) + "\n")
    print(receipt)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=2)
    args = parser.parse_args()
    stage(args.control, args.output, args.seed)
