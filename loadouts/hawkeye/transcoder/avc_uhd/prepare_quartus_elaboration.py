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
    "i_mb_type": ("syntax/avc_cabac_i_mb_type.sv", None),
    "i_pred": ("syntax/avc_cabac_i_pred.sv", None),
    "i_cbp_qp": ("syntax/avc_cabac_i_cbp_qp.sv", None),
    "pb_mb_type": ("syntax/avc_cabac_pb_mb_type.sv", None),
    "pb_sub_mb_type": ("syntax/avc_cabac_sub_mb_type.sv", None),
    "poc": ("avc_uhd_poc_type0.sv", None),
    "display_order": ("avc_uhd_display_order.sv", None),
    "references": ("reference/avc_uhd_reference_pictures.sv", None),
    "pps_scaling": ("scaling/avc_pps_scaling_lists.sv", None),
    "weight_store": ("scaling/avc_sony_weight_store.sv", None),
    "i16_dc_map": ("residual/avc_cabac_i16_dc_map.sv", None),
    "i16_dc_level": ("residual/avc_cabac_i16_dc_level.sv", None),
    "i16_ac_map": ("residual/avc_cabac_i16_ac_map.sv", None),
    "i16_ac_level": ("residual/avc_cabac_i16_dc_level.sv", ("CATEGORY1_AC", 1)),
    "inverse_scale": ("avc_uhd_inverse_scale.sv", None),
    "dc_transform": ("avc_uhd_dc_transform.sv", None),
    "i16_first_luma": ("avc_uhd_i16_first_luma.sv", None),
    "chroma_intra": ("avc_uhd_chroma_intra_predict.sv", None),
    "intra16": ("avc_uhd_intra16_predict.sv", None),
    "intra8": ("avc_uhd_intra8_predict.sv", None),
    "intra8_reconstruct": ("avc_uhd_intra8_reconstruct.sv", None),
    "reconstruct4": ("avc_uhd_reconstruct_block.sv", ("SIZE", 4)),
    "reconstruct8": ("avc_uhd_reconstruct_block.sv", ("SIZE", 8)),
}
INCLUDES = ("cabac/avc_cabac_context_420_table.svh", "cabac/avc_cabac_tables.svh")
DEPENDENCIES = {
    "i16_ac_map": ("residual/avc_cabac_i16_dc_map.sv",),
    "i16_first_luma": ("avc_uhd_dc_transform.sv", "avc_uhd_inverse_scale.sv", "avc_uhd_reconstruct_block.sv"),
    "intra8_reconstruct": ("avc_uhd_intra8_predict.sv", "avc_uhd_reconstruct_block.sv"),
}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def prepare(output):
    sources = {module for module, _ in TOPS.values()} | set(INCLUDES)
    sources.update(source for dependencies in DEPENDENCIES.values() for source in dependencies)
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

    for project, (module, parameter) in TOPS.items():
        path = output / project
        path.mkdir()
        top = Path(module).stem
        direct_sources = (module, *DEPENDENCIES.get(project, ()))
        (path / f"{project}.qpf").write_text(f'QUARTUS_VERSION = "26.3"\nPROJECT_REVISION = "{project}"\n')
        (path / f"{project}.qsf").write_text(
            'set_global_assignment -name FAMILY "Arria 10"\n'
            f"set_global_assignment -name DEVICE {PART}\n"
            f"set_global_assignment -name TOP_LEVEL_ENTITY {top}\n"
            "set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files\n"
            "set_global_assignment -name SEARCH_PATH ../rtl\n"
            + "".join(f"set_global_assignment -name SYSTEMVERILOG_FILE ../rtl/{Path(source).name}\n" for source in direct_sources)
            + (f"set_parameter -name {parameter[0]} {parameter[1]}\n" if parameter else "")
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
