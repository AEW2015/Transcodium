#!/usr/bin/env python3
"""Seal the exact two-band, two-read-credit AVC board sources without running Quartus."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

from replay_prores_pcm import BUILD, TRANSCODER, digest, replace


SHELL = BUILD / "hawkeye-shell"
DONOR = SHELL / "avc-av1-diagnostic-banked-v2"
PROJECT = "hawkeye_prores_av1_fit"
SOURCE_CHANGES = {"avc_pcm_nv12_packet.sv", "avc_memory_nv12.sv", "prores_memory_arbiter.sv"}
TOP = PROJECT + ".sv"
QSF = PROJECT + ".qsf"
ASSIGNMENTS = {"SYSTEMVERILOG_FILE", "VERILOG_FILE", "QIP_FILE", "SDC_FILE"}


def validate_file(root, name, expected):
    path = root / name
    if digest(path) != expected:
        raise ValueError(f"sealed source dependency changed: {path}")
    return path


def load_model(receipt, baseline):
    report = json.loads(receipt.read_text())
    if (report["overlap_bands"] is not True or report["decoder_read_credits"] != 2 or
            report["baseline_receipt_sha256"] != baseline["route_replay_receipt_sha256"] or
            report["physical_manifest_sha256"] != digest(DONOR / "preparation.json") or
            len(report["frames"]) != 7 or len(report["distinct_decoded_surfaces"]) != 7):
        raise ValueError("expected the matched seven-picture two-band/two-credit replay")
    if (digest(Path(report["replay"][3])) != report["capture_sha256"] or
            digest(Path(report["replay"][2])) != report["capture_sha256"]):
        raise ValueError("replay capture or independent AV1 output oracle changed")
    for path, expected in report["source_hashes"].items():
        validate_file(Path(path).parent, Path(path).name, expected)
    return report


def stage(output, receipt):
    if output.parent != DONOR.parent:
        raise ValueError("stage in a sibling directory so the same relative vendor IP paths remain valid")
    baseline = json.loads((DONOR / "preparation.json").read_text())
    model = load_model(receipt, baseline)
    model_sources = {Path(path).name: (Path(path), expected) for path, expected in model["source_hashes"].items()}
    qsf = "".join(line for line in (DONOR / QSF).read_text().splitlines(keepends=True)
                  if not line.startswith("set_global_assignment -name LAST_QUARTUS_VERSION "))
    if sha256(qsf.encode()).hexdigest() != baseline["project_files"][QSF]:
        raise ValueError("physical baseline QSF changed beyond its generated Quartus version metadata")

    source_data = {}
    for name, expected in baseline["sources"].items():
        physical = validate_file(DONOR, name, expected)
        if ".." in Path(name).parts:
            continue
        path = Path(name)
        if path.parts[0] == "route-rtl":
            modeled, live_hash = model_sources[path.name]
            if (live_hash != expected) != (path.name in SOURCE_CHANGES):
                raise ValueError(f"unexpected model/physical delta on {name}")
            if path.name in SOURCE_CHANGES:
                physical = modeled
        source_data[name] = physical.read_bytes()

    changed = {f"route-rtl/{name}": model_sources[name][1] for name in SOURCE_CHANGES}
    id_inputs = {
        "physical_manifest_sha256": digest(DONOR / "preparation.json"),
        "exact_model_receipt_sha256": digest(receipt),
        "physical_source_replacements": changed,
        "project_qsf_sha256": baseline["project_files"][QSF],
    }
    assignments = {}
    for line in qsf.splitlines():
        if not line.startswith("set_global_assignment -name "):
            continue
        words = shlex.split(line)
        if words[2] in ASSIGNMENTS:
            name = words[3]
            if name in assignments:
                raise ValueError(f"duplicated source assignment {name}")
            assignments[name] = words[2]
    external = {name: digest(DONOR / name) for name in assignments if ".." in Path(name).parts}
    id_inputs["external_dependencies_sha256"] = external
    base_id = sha256(json.dumps(id_inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    source_data[TOP] = replace(source_data[TOP].decode(), baseline["expected_base_id"], base_id).encode()

    output.mkdir()
    for name, data in source_data.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    for name, expected in baseline["project_files"].items():
        if name == QSF:
            (output / name).write_text(qsf)
        else:
            (output / name).write_bytes(validate_file(DONOR, name, expected).read_bytes())
    for name in assignments:
        if not (output / name).is_file():
            raise ValueError(f"staged QSF is missing {name}")

    rtl = [str(output / "route-rtl" / Path(source).name) for source in model["build"]
           if Path(source).suffix in {".v", ".sv"} and (output / "route-rtl" / Path(source).name).is_file()]
    framed = str((output / "../../../transcoder/hawkeye_frame_pkg.sv").resolve(strict=True))
    tool = Path(model["build"][0])
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    lint_route = [str(tool), "--lint-only", "--assert", "--timescale-override", "1ns/1ps", "--top-module",
                  "hawkeye_avc_persona", "-Iroute-rtl", framed, *rtl, "hawkeye_avc_persona.sv"]
    lint_board = [sys.executable, "-B", str(TRANSCODER / "shell/lint_codec_fit.py"), str(output),
                  "--verilator", str(tool)]
    with (output / "codec-route-lint.log").open("w") as log:
        subprocess.run(lint_route, env=env, check=True, cwd=output, stdout=log, stderr=subprocess.STDOUT)
    with (output / "full-board-lint.log").open("w") as log:
        subprocess.run(lint_board, env=env, check=True, cwd=output, stdout=log, stderr=subprocess.STDOUT)
    board_log = output / f"lint-{PROJECT}/verilator.log"
    route_log = output / "codec-route-lint.log"
    prepared = {
        **baseline,
        "scope": "source-only board sibling with exact banked 1080p AVC overlap and two decoder read credits",
        "expected_base_id": base_id,
        "base_id_inputs": id_inputs,
        "predecessor_base_id": baseline["expected_base_id"],
        "predecessor_project": str(DONOR),
        "qualified_model_path": str(receipt),
        "route_replay_receipt_sha256": digest(receipt),
        "sources": {name: digest(output / name) for name in baseline["sources"]},
        "project_files": {name: digest(output / name) for name in baseline["project_files"]},
        "qsf_inputs": {name: {"assignment": kind, "sha256": digest(output / name)}
                       for name, kind in assignments.items()},
        "route_replacements_sha256": changed,
        "source_improvements": ["overlap alternating 1080p band fill with previous-band DDR writes",
                                "allow two ordered outstanding compressed-input reads on AVC decoder ID0"],
        "structural_lint": {
            "codec_exact_route": {"command": lint_route, "log_sha256": digest(route_log)},
            "full_board_ports": {"command": lint_board, "log_sha256": digest(board_log),
                                 "warning_codes": sorted(set(re.findall(r"%Warning-([A-Z0-9]+):", board_log.read_text())))},
        },
        "band_ram": {"source": "route-rtl/avc_pcm_nv12_packet.sv", "generate_instance": "band_lane",
                     "logical_memories": 32, "depth_words_per_lane": 4096, "word_bits": 8,
                     "attribute": "M20K, no_rw_check", "fit_mapping_verified": False},
        "quartus_run": False,
        "hardware_run": False,
    }
    (output / "preparation.json").write_text(json.dumps(prepared, indent=2) + "\n")
    print(output / "preparation.json", base_id, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("model_receipt", type=Path)
    args = parser.parse_args()
    stage(args.output.resolve(), args.model_receipt.resolve(strict=True))
