#!/usr/bin/env python3
"""Stage the verified three-plane AV1 overlap tile for Arria 10 synthesis."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
from runpy import run_path
from shutil import copyfile


HERE = Path(__file__).resolve().parent
AV1 = HERE.parents[1]
HAWKEYE = AV1.parents[1]
TOP = "av1_camera_overlap_tile"
RECEIPT = HERE / "camera-overlap-result.json"
PORTS = (
    "rst", "tile_init_valid", "tile_init_ready", "tile_enable_update", "block_x[*]", "block_y[*]",
    "border_valid[*]", "border_ready[*]", "pixel_valid[*]", "pixel_ready[*]",
    "recon_valid[*]", "recon_ready[*]", "recon_last[*]", "summary_valid[*]", "summary_ready[*]",
    "summary_nonzero[*]", "out_valid", "out_ready", "out_byte[*]", "out_last", "tile_length[*]", "tile_error",
)
PLANE_PORTS = ("top_border", "left_border", "samples", "recon_x", "recon_y", "recon_pixels", "summary_dc")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new project directory")
    args = parser.parse_args()
    probe = run_path(str(AV1 / "scan/prepare_arria10_fit.py"))
    source_names = (*probe["SCAN_SOURCES"], *probe["ENTROPY_SOURCES"], "entropy/neighbors/av1_coeff_neighbors.sv",
                    "entropy/av1_coeff_cdf.sv", "entropy/av1_coeff_cdf_defaults.svh",
                    "mode/av1_dc_mode_intervals.sv", "mode/av1_dc_camera_tile_writer.sv",
                    "mode/overlap/av1_camera_overlap_plane.sv", f"mode/overlap/{TOP}.sv")
    sources = {f"transcoder/av1/{name}": AV1 / name for name in source_names}
    sources[probe["WRITER"]] = HAWKEYE / probe["WRITER"]
    expected = json.loads(RECEIPT.read_text())["source_sha256"]
    hashes = {relative: digest(path) for relative, path in sources.items()}
    for relative, path in sources.items():
        if hashes[relative] != expected.get(path.name):
            raise ValueError(f"{relative} differs from the verified overlap source")

    output = args.output.resolve()
    output.mkdir()
    rtl = output / "rtl"
    rtl.mkdir()
    for path in sources.values():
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
                       for path in sources.values() if path.suffix == ".sv")
    virtual_ports = (*PORTS, *(f"{port}[{plane}][*]" for port in PLANE_PORTS for plane in range(3)))
    assignments.extend(f"set_instance_assignment -name VIRTUAL_PIN ON -to {{{port}}}" for port in virtual_ports)
    assignments.append(f"set_global_assignment -name SDC_FILE {TOP}.sdc")
    (output / f"{TOP}.qsf").write_text("\n".join(assignments) + "\n")
    (output / f"{TOP}.sdc").write_text(probe["SDC"])
    manifest = {"device": probe["DEVICE"], "top": TOP, "threads": 2, "synthesis_only": True,
                "clock_period_ns": 8.0, "overlap_verification_receipt_sha256": digest(RECEIPT), "sources": hashes}
    (output / "source_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
