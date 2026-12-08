#!/usr/bin/env python3
"""Stage the shared-chroma camera tile for a comparable Arria 10 synthesis run."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
from runpy import run_path
from shutil import copyfile


HERE = Path(__file__).resolve().parent
MODE = HERE.parent
AV1 = MODE.parent
HAWKEYE = AV1.parents[1]
TOP = "av1_camera_buffered_tile"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new project directory")
    parser.add_argument("--receipt", type=Path, help="verify against a completed default-depth buffered replay")
    args = parser.parse_args()
    fixture = run_path(str(HERE / "test_av1_camera_buffered.py"))
    common = run_path(str(MODE / "overlap/prepare_arria10_synthesis.py"))
    probe = run_path(str(AV1 / "scan/prepare_arria10_fit.py"))
    sources = fixture["codec_sources"]()
    verified = json.loads((MODE / "overlap/camera-overlap-result.json").read_text())["source_sha256"]
    if args.receipt:
        receipt = json.loads(args.receipt.read_text())
        if receipt["fifo_capacity"] != 512:
            raise ValueError("synthesis probe uses the default 512-entry chroma FIFO")
        verified = receipt["source_sha256"]
    hashes = {str(path.relative_to(HAWKEYE)): digest(path) for path in sources}
    for path in sources:
        if (args.receipt or path.parent != HERE) and hashes[str(path.relative_to(HAWKEYE))] != verified.get(path.name):
            raise ValueError(f"{path.name} differs from the verified camera tile")

    output = args.output.resolve()
    output.mkdir()
    rtl = output / "rtl"
    rtl.mkdir()
    for path in sources:
        copyfile(path, rtl / path.name)
    (output / f"{TOP}.qpf").write_text(f'QUARTUS_VERSION = "26.3"\nPROJECT_REVISION = "{TOP}"\n')
    assignments = [
        'set_global_assignment -name FAMILY "Arria 10"',
        f"set_global_assignment -name DEVICE {probe['DEVICE']}",
        f"set_global_assignment -name TOP_LEVEL_ENTITY {TOP}",
        "set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files",
        "set_global_assignment -name NUM_PARALLEL_PROCESSORS 2",
        "set_global_assignment -name SEARCH_PATH rtl",
    ]
    assignments.extend(f"set_global_assignment -name SYSTEMVERILOG_FILE rtl/{path.name}"
                       for path in sources if path.suffix == ".sv")
    ports = (*common["PORTS"], *(f"{port}[{plane}][*]" for port in common["PLANE_PORTS"] for plane in range(3)))
    assignments.extend(f"set_instance_assignment -name VIRTUAL_PIN ON -to {{{port}}}" for port in ports)
    assignments.append(f"set_global_assignment -name SDC_FILE {TOP}.sdc")
    (output / f"{TOP}.qsf").write_text("\n".join(assignments) + "\n")
    (output / f"{TOP}.sdc").write_text(probe["SDC"])
    manifest = {"device": probe["DEVICE"], "top": TOP, "threads": 2, "synthesis_only": True,
                "clock_period_ns": 8.0, "chroma_fifo_capacity": 512, "sources": hashes}
    if args.receipt:
        manifest["camera_verification_receipt_sha256"] = digest(args.receipt)
    (output / "source_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
