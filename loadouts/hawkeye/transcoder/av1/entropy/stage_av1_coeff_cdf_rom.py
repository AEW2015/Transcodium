#!/usr/bin/env python3
"""Stage the existing AV1 coefficient seed table as a synchronous M20K ROM."""

import argparse
from hashlib import sha256
from pathlib import Path
import re


CDF_SHA = "7af5696c5645221813f35b822a5ebe6a2efb448bc79241c3d5e04aa190adb00e"
DEFAULTS_SHA = "64dff5b507e4c62d590811b6d89168a52edc49e0cf91bf0b262900465ea7a469"
ROM_IMAGE = "p1_av1_coeff_cdf_small_seeds.hex"


def stage(source, defaults, output):
    baseline, tables = source.read_bytes(), defaults.read_bytes()
    if (sha256(baseline).hexdigest(), sha256(tables).hexdigest()) != (CDF_SHA, DEFAULTS_SHA):
        raise ValueError("the CDF source or default tables differ from the pinned baseline")
    rows = re.findall(rb"11'd(\d+): return 48'h([0-9a-f]{12});", tables)
    if [int(address) for address, _ in rows] != list(range(1088)):
        raise ValueError("the four small coefficient seed tables must have 272 contiguous rows each")

    declaration = b"    logic [47:0] small_seed;\n"
    lookup = b"small_seed <= small_default(11'(bucket) * 11'd272 + 11'(input_row));"
    candidate = baseline.replace(declaration, declaration + b"""    // Preserve the existing coefficient-token read boundary.
    (* ramstyle = "M20K" *) logic [47:0] small_seed_rom [0:4*SMALL_ROWS-1];
    initial $readmemh("p1_av1_coeff_cdf_small_seeds.hex", small_seed_rom);
""").replace(lookup, b"small_seed <= small_seed_rom[11'(bucket) * 11'd272 + 11'(input_row)];")

    output.mkdir(parents=True)
    candidate_path = output / source.name
    rom_path = output / ROM_IMAGE
    candidate_path.write_bytes(candidate)
    rom_path.write_bytes(b"\n".join(value for _, value in rows) + b"\n")
    return candidate_path, rom_path


def stage_comparison(source, candidate, output):
    """Put both CDFs on the same token stream and compare their observable cycle behavior."""
    original = source.read_text()
    module = "module av1_coeff_cdf ("
    output.mkdir(parents=True)
    wrapper = output / "av1_coeff_cdf.sv"
    control = output / "av1_coeff_cdf_control.sv"
    rom = output / "av1_coeff_cdf_rom.sv"
    control.write_text(original.replace(module, "module av1_coeff_cdf_control ("))
    rom.write_text(candidate.read_text().replace(module, "module av1_coeff_cdf_rom ("))
    wrapper.write_text(original[:original.index("\n);") + 3] + """

    logic reference_tile_init_ready, reference_in_ready, reference_out_valid, reference_tile_error;
    logic [15:0] reference_icdf_before, reference_icdf_after;
    logic [3:0] reference_symbol, reference_alphabet;

    av1_coeff_cdf_rom candidate (.*);
    av1_coeff_cdf_control control (
        .tile_init_ready(reference_tile_init_ready),
        .in_ready(reference_in_ready),
        .out_valid(reference_out_valid),
        .out_icdf_before(reference_icdf_before),
        .out_icdf_after(reference_icdf_after),
        .out_symbol(reference_symbol),
        .out_alphabet(reference_alphabet),
        .tile_error(reference_tile_error),
        .*
    );

    always @(posedge clk) begin
        if (!rst) begin
            if ({tile_init_ready, in_ready, out_valid, tile_error} !==
                {reference_tile_init_ready, reference_in_ready, reference_out_valid, reference_tile_error})
                $fatal(1, "CDF verdict or handshake changed");
            if (out_valid && {out_icdf_before, out_icdf_after, out_symbol, out_alphabet} !==
                {reference_icdf_before, reference_icdf_after, reference_symbol, reference_alphabet})
                $fatal(1, "CDF entropy token changed");
        end
    end
endmodule
""")
    return wrapper, control, rom


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "defaults", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    stage(args.source, args.defaults, args.output)


if __name__ == "__main__":
    main()
