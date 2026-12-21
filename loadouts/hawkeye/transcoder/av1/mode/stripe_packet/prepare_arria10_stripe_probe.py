#!/usr/bin/env python3
"""Stage the verified stripe stores and native line reader for licensed synthesis."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
from shutil import copyfile


HERE = Path(__file__).resolve().parent
STRIPE = HERE.parent / "stripe_prefetch"
AV1 = HERE.parents[1]
TOP = "av1_camera_stripe_buffer"
PORTS = (
    "rst", "fill_valid", "fill_ready", "fill_slot", "fill_bank", "fill_lease[*]", "fill_stripe[*]",
    "fill_y[*]", "fill_uv[*]", "fill_done_valid", "fill_done_ready", "fill_done_slot", "fill_done_bank",
    "fill_done_lease[*]", "fill_done_stripe[*]", "fill_done_status[*]", "serve_start_valid",
    "serve_start_ready", "serve_start_slot", "serve_start_bank", "serve_start_lease[*]", "serve_start_stripe[*]",
    "serve_finish_valid", "serve_finish_ready", "retired_valid", "retired_ready", "retired_slot",
    "retired_bank", "retired_lease[*]", "retired_stripe[*]", "req_valid[*]", "req_uv[*]", "req_ready[*]",
    "rsp_valid[*]", "rsp_error[*]", "rsp_ready[*]", "arvalid", "arready", "araddr[*]", "arlen[*]",
    "arid[*]", "rvalid", "rready", "rdata[*]", "rid[*]", "rresp[*]", "rlast",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new project directory")
    args = parser.parse_args()
    probe = run_path(str(AV1 / "scan/prepare_arria10_fit.py"))
    receipt = STRIPE / "camera-stripe-buffer-result.json"
    verified = json.loads(receipt.read_text())["source_sha256"]
    sources = tuple(STRIPE / name for name in ("av1_camera_stripe_reader.sv", f"{TOP}.sv"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in sources}
    if any(digest != verified.get(name) for name, digest in hashes.items()):
        raise ValueError("stripe synthesis sources differ from the directed replay")
    output = args.output.resolve()
    output.mkdir()
    for path in sources:
        copyfile(path, output / path.name)
    (output / f"{TOP}.qpf").write_text(f'QUARTUS_VERSION = "26.3"\nPROJECT_REVISION = "{TOP}"\n')
    assignments = [
        'set_global_assignment -name FAMILY "Arria 10"',
        f"set_global_assignment -name DEVICE {probe['DEVICE']}",
        f"set_global_assignment -name TOP_LEVEL_ENTITY {TOP}",
        "set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files",
        "set_global_assignment -name NUM_PARALLEL_PROCESSORS 2",
    ]
    assignments.extend(f"set_global_assignment -name SYSTEMVERILOG_FILE {path.name}" for path in sources)
    buses = tuple(f"{name}[{i}][*]" for name in ("req_row", "req_column", "req_word", "rsp_data") for i in range(2))
    assignments.extend(f"set_instance_assignment -name VIRTUAL_PIN ON -to {{{port}}}" for port in (*PORTS, *buses))
    assignments.append(f"set_global_assignment -name SDC_FILE {TOP}.sdc")
    (output / f"{TOP}.qsf").write_text("\n".join(assignments) + "\n")
    (output / f"{TOP}.sdc").write_text(probe["SDC"])
    manifest = {"device": probe["DEVICE"], "top": TOP, "threads": 2, "synthesis_only": True,
                "clock_period_ns": 8.0, "stripe_verification_sha256": sha256(receipt.read_bytes()).hexdigest(),
                "source_sha256": hashes}
    (output / "source_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
