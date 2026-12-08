#!/usr/bin/env python3
"""Stage a single-clock AV1 block placement probe on the HawkEye Arria 10."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
from shutil import copyfile


HERE = Path(__file__).resolve().parent
DEVICE = "10AX048E4F29E3SG"
SCAN_SOURCES = (
    "intra/av1_dc_predict_square.sv",
    "quality/av1_dct_line.sv", "quality/av1_dct_square_core.sv", "quality/av1_fdct_square.sv",
    "quality/av1_qcoeff_square.sv", "quality/av1_transform_quantize.sv", "quality/av1_idct_square.sv",
    "quality/av1_transform_reconstruct.sv", "quality/av1_dc_transform_reconstruct.sv",
    "quality/av1_dct_schedule.svh", "quality/av1_qcoeff_tables.svh",
    "scan/av1_coeff_scan.sv", "scan/av1_dc_scanned_block.sv",
)
ENTROPY_SOURCES = (
    "scan/av1_coeff_context.sv", "scan/av1_eob_symbols.sv",
    "entropy/av1_coeff_events.sv", "entropy/av1_dc_entropy_block.sv",
)
TILE_SOURCES = ("entropy/av1_coeff_cdf.sv", "entropy/av1_coeff_cdf_defaults.svh",
                "entropy/av1_coeff_tile_writer.sv", "entropy/av1_dc_coeff_tile.sv")
LIVE_SOURCES = ("entropy/neighbors/av1_coeff_neighbors.sv", "entropy/neighbors/av1_dc_live_coeff_tile.sv")
CAMERA_SOURCES = ("entropy/av1_coeff_cdf.sv", "entropy/av1_coeff_cdf_defaults.svh", "mode/av1_dc_mode_intervals.sv",
                  "mode/av1_dc_camera_tile_writer.sv")
LIVE_CAMERA_SOURCES = ("entropy/neighbors/av1_coeff_neighbors.sv", "mode/live/av1_dc_live_camera_tile.sv")
WRITER = "quartus/prores-hevc-1080p/pcm-rtl/av1_tile_range_writer.sv"
COMMON_PORTS = (
    "rst", "border_valid", "border_ready", "top_border[*]", "left_border[*]", "top_available", "left_available",
    "tile_top", "tile_left", "pixel_valid", "pixel_ready", "samples[*]", "dc_qindex[*]", "ac_qindex[*]",
    "frequency_count[*]", "block_active", "prediction_dc[*]", "recon_valid", "recon_ready", "recon_x[*]",
    "recon_y[*]", "recon_pixels[*]", "recon_last", "accepted_nonzero[*]",
)
SCAN_PORTS = (
    "block_valid", "block_ready",
    "block_eob[*]", "block_error", "coeff_valid", "coeff_ready", "coeff_level[*]", "coeff_index[*]",
    "coeff_x[*]", "coeff_y[*]", "coeff_last",
)
ENTROPY_PORTS = (
    "chroma", "dc_sign_context[*]", "txb_skip_context[*]", "symbol_valid", "symbol_ready", "symbol_kind[*]", "symbol_context[*]",
    "symbol_value[*]", "symbol_alphabet[*]", "symbol_chroma", "done_valid", "done_ready", "done_error",
    "done_nonzero", "done_dc[*]",
)
TILE_PORTS = (
    "tile_init_valid", "tile_init_ready", "tile_base_qindex[*]", "tile_enable_update",
    "tile_finish_valid", "tile_finish_ready", "summary_valid", "summary_ready", "summary_nonzero", "summary_dc[*]",
    "out_valid", "out_ready", "out_byte[*]", "out_last", "tile_length[*]", "tile_error",
)
LIVE_CAMERA_PORTS = (
    "rst", "tile_init_valid", "tile_init_ready", "tile_enable_update", "block_plane[*]", "block_x[*]", "block_y[*]",
    "border_valid", "border_ready", "top_border[*]", "left_border[*]", "pixel_valid", "pixel_ready", "samples[*]",
    "recon_valid", "recon_ready", "recon_x[*]", "recon_y[*]", "recon_pixels[*]", "recon_last", "summary_valid",
    "summary_ready", "summary_nonzero", "summary_dc[*]", "out_valid", "out_ready", "out_byte[*]", "out_last",
    "tile_length[*]", "tile_error",
)
SDC = """create_clock -name codec -period 8.000 [get_ports {clk}]
set block_inputs [remove_from_collection [all_inputs] [get_ports {clk}]]
set block_outputs [all_outputs]
set_input_delay -clock [get_clocks {codec}] -max 0.000 $block_inputs
set_input_delay -clock [get_clocks {codec}] -min 0.000 $block_inputs
set_output_delay -clock [get_clocks {codec}] -max 0.000 $block_outputs
set_output_delay -clock [get_clocks {codec}] -min 0.000 $block_outputs
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new project directory")
    parser.add_argument("--size", type=int, choices=(16, 32))
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument("--entropy", action="store_true", help="include coefficient syntax scheduling after the scan")
    stage.add_argument("--tile", action="store_true", help="include both transform sizes and the adaptive coefficient tile writer")
    stage.add_argument("--live-tile", action="store_true", help="include live tile-local coefficient neighbor state")
    stage.add_argument("--live-camera", action="store_true", help="stage the complete live q120 camera tile")
    args = parser.parse_args()
    if args.live_camera:
        if args.size:
            parser.error("the camera tile already includes both transform sizes")
        top = "av1_dc_live_camera_tile"
        sources = SCAN_SOURCES + ENTROPY_SOURCES + CAMERA_SOURCES + LIVE_CAMERA_SOURCES + (WRITER,)
        ports = LIVE_CAMERA_PORTS
    elif args.tile or args.live_tile:
        if args.size:
            parser.error("the tile projects already include both transform sizes")
        top = "av1_dc_coeff_tile"
        sources = SCAN_SOURCES + ENTROPY_SOURCES + TILE_SOURCES + (WRITER,)
        internal = {"block_active", "prediction_dc[*]", "accepted_nonzero[*]"}
        if args.live_tile:
            top = "av1_dc_live_coeff_tile"
            sources += LIVE_SOURCES
            internal.update(("tile_top", "tile_left"))
            context_ports = ("block_plane[*]", "block_x[*]", "block_y[*]")
        else:
            context_ports = ("chroma", "dc_sign_context[*]", "txb_skip_context[*]")
        ports = tuple(port for port in COMMON_PORTS if port not in internal) + TILE_PORTS + context_ports
    else:
        if not args.size:
            parser.error("select --size 16 or --size 32 for a block project")
        top = "av1_dc_entropy_block" if args.entropy else "av1_dc_scanned_block"
        sources = SCAN_SOURCES + (ENTROPY_SOURCES if args.entropy else ())
        ports = COMMON_PORTS + (ENTROPY_PORTS if args.entropy else SCAN_PORTS)
    output = args.output.resolve()
    rtl = output / "rtl"
    output.mkdir()
    rtl.mkdir()
    hashes = {}
    for relative in sources:
        source = (HERE.parents[2] if relative == WRITER else HERE.parent) / relative
        target = rtl / source.name
        copyfile(source, target)
        with target.open("rb") as stream:
            hashes[relative] = file_digest(stream, "sha256").hexdigest()
    (output / f"{top}.qpf").write_text(f'QUARTUS_VERSION = "26.3"\nPROJECT_REVISION = "{top}"\n')
    qsf = [
        'set_global_assignment -name FAMILY "Arria 10"',
        f"set_global_assignment -name DEVICE {DEVICE}",
        f"set_global_assignment -name TOP_LEVEL_ENTITY {top}",
        "set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files",
        "set_global_assignment -name NUM_PARALLEL_PROCESSORS 4",
        "set_global_assignment -name SEARCH_PATH rtl",
    ]
    if args.size:
        qsf.append(f"set_parameter -name SIZE {args.size}")
    qsf.extend(f"set_global_assignment -name SYSTEMVERILOG_FILE rtl/{Path(source).name}"
               for source in sources if source.endswith(".sv"))
    qsf.extend(f"set_instance_assignment -name VIRTUAL_PIN ON -to {{{port}}}" for port in ports)
    qsf.append(f"set_global_assignment -name SDC_FILE {top}.sdc")
    (output / f"{top}.qsf").write_text("\n".join(qsf) + "\n")
    (output / f"{top}.sdc").write_text(SDC)
    manifest = {"device": DEVICE, "top": top, "size": args.size, "sources": hashes}
    (output / "source_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
