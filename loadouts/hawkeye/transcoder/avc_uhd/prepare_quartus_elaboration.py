#!/usr/bin/env python3
"""Stage isolated Sony AVC RTL elaboration projects for HawkEye's Arria 10."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
from shutil import copyfile


HERE = Path(__file__).resolve().parent
PART = "10AX048E4F29E3SG"
TOPS = {
    "annexb": ("ingress/avc_annexb_rbsp.sv", None),
    "header": ("ingress/avc_header_prefix.sv", None),
    "cabac": ("cabac/avc_cabac_bin_decoder.sv", None),
    "context_init": ("cabac/avc_cabac_context_init.sv", None),
    "context_rom": ("cabac/avc_cabac_context_rom.sv", None),
    "slice_feeder": ("cabac/avc_cabac_slice_feeder.sv", None),
    "mb_skip": ("syntax/avc_cabac_mb_skip.sv", None),
    "poc": ("avc_uhd_poc_type0.sv", None),
    "display_order": ("avc_uhd_display_order.sv", None),
    "pps_scaling": ("scaling/avc_pps_scaling_lists.sv", None),
    "inverse_scale": ("avc_uhd_inverse_scale.sv", None),
    "intra16": ("avc_uhd_intra16_predict.sv", None),
    "reconstruct4": ("avc_uhd_reconstruct_block.sv", 4),
    "reconstruct8": ("avc_uhd_reconstruct_block.sv", 8),
}
INCLUDES = ("cabac/avc_cabac_context_420_table.svh", "cabac/avc_cabac_tables.svh")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def prepare(output):
    sources = {module for module, _ in TOPS.values()} | set(INCLUDES)
    for source in sources:
        if not (HERE / source).is_file():
            raise FileNotFoundError(HERE / source)
    output.mkdir()
    rtl = output / "rtl"
    rtl.mkdir()
    hashes = {}
    for source in sorted(sources):
        destination = rtl / Path(source).name
        copyfile(HERE / source, destination)
        hashes[source] = digest(destination)

    for project, (module, size) in TOPS.items():
        path = output / project
        path.mkdir()
        top = Path(module).stem
        (path / f"{project}.qpf").write_text(f'QUARTUS_VERSION = "26.3"\nPROJECT_REVISION = "{project}"\n')
        (path / f"{project}.qsf").write_text(
            'set_global_assignment -name FAMILY "Arria 10"\n'
            f"set_global_assignment -name DEVICE {PART}\n"
            f"set_global_assignment -name TOP_LEVEL_ENTITY {top}\n"
            "set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files\n"
            "set_global_assignment -name SEARCH_PATH ../rtl\n"
            f"set_global_assignment -name SYSTEMVERILOG_FILE ../rtl/{Path(module).name}\n"
            + (f"set_parameter -name SIZE {size}\n" if size else "")
        )

    (output / "decks.txt").write_text("\n".join(TOPS) + "\n")
    (output / "source_manifest.json").write_text(json.dumps({"device": PART, "sources": hashes}, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.output)


if __name__ == "__main__":
    main()
