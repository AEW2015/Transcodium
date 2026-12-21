#!/usr/bin/env python3
"""Expose one accepted SIG/LAST pair on the exact Sony I16 map and owner chain."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path


DC_MAP = "avc_cabac_i16_dc_map.sv"
AC_MAP = "avc_cabac_i16_ac_map.sv"
DC = "avc_cabac_i16_luma_dc.sv"
AC = "avc_cabac_i16_luma_ac.sv"
MACROBLOCK = "avc_cabac_i16_macroblock420.sv"
PINS = {
    DC_MAP: "10f40bb6fb3b1e43df44c16b174b25f518549d205876f2beb99b38268d7dd8e3",
    AC_MAP: "d59ae80dfa27ccfd838414e3d4a20525108ddcd7cb1edabf0ec6720af80d5036",
    DC: "4b0588b842bf8a4603918271a3c49e0b8ea93247caf52cd05ce95301ecfb15f0",
    AC: "7759c15636eec974b03522d3d44eae81fcb66dd3894a91a7ba7060933155fda8",
    MACROBLOCK: "e6ca06f96851f4b8314aebc344438234c44768c7585a6514986bc010e2d4bd4d",
}


def change(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one sealed I16 map anchor for {old!r}")
    return source.replace(old, new)


def map_pair(source):
    source = change(source, "    assign successor = bin_rsp_value ? branch_one : branch_zero;", """    // The arithmetic supplies a second result only for an accepted SIG=1.
    // A paired LAST=0 advances through the already registered SIG successor.
    wire paired_map_result = bin_rsp_pair && bin_kind == SIGNIFICANT && bin_rsp_value;
    assign successor = paired_map_result ? (bin_rsp_last ? '0 : branch_zero) :
                       (bin_rsp_value ? branch_one : branch_zero);""")
    source = change(source, "assign offer_successor = bin_rsp_ready && bin_rsp_valid && !bin_rsp_error && successor.valid;",
                    "wire malformed_pair = bin_rsp_pair && !paired_map_result;\n"
                    "    assign offer_successor = bin_rsp_ready && bin_rsp_valid && !bin_rsp_error && !malformed_pair && successor.valid;")
    source = change(source, "if (bin_rsp_error) begin", "if (bin_rsp_error || malformed_pair) begin")
    source = change(source, "                    end else if (bin_kind == SIGNIFICANT && bin_rsp_value) begin", """                    end else if (paired_map_result) begin
                        out_significant[position] <= 1;
                        if (bin_rsp_last) begin
                            out_nonzero <= out_nonzero + 1'b1;
                            out_last <= position;
                            state <= OUTPUT;
                        end else if (position == INFERRED_POSITION - 1'b1) begin
                            out_nonzero <= out_nonzero + 5'd2;
                            out_significant[INFERRED_POSITION] <= 1;
                            out_last <= INFERRED_POSITION;
                            state <= OUTPUT;
                        end else begin
                            out_nonzero <= out_nonzero + 1'b1;
                            position <= position + 1'b1;
                            state <= request_taken ? RESPONSE : REQUEST;
                        end
                    end else if (bin_kind == SIGNIFICANT && bin_rsp_value) begin""")
    return source


def replacements(files):
    staged = {}
    for name, expected in PINS.items():
        body = files[name]
        if sha256(body).hexdigest() != expected:
            raise ValueError(f"I16 pair scope requires the sealed {name}")
        source = change(body.decode(), "bin_rsp_value, bin_rsp_error,", "bin_rsp_value, bin_rsp_error, bin_rsp_pair, bin_rsp_last,")
        if name == DC_MAP:
            source = map_pair(source)
        if name == AC_MAP:
            source = change(source, ".bin_rsp_value, .bin_rsp_error,", ".bin_rsp_value, .bin_rsp_error, .bin_rsp_pair, .bin_rsp_last,")
        if name in (DC, AC):
            source = change(source, ".bin_rsp_ready(map_rsp_ready), .bin_rsp_value, .bin_rsp_error,",
                            ".bin_rsp_ready(map_rsp_ready), .bin_rsp_value, .bin_rsp_error, .bin_rsp_pair, .bin_rsp_last,")
        if name == MACROBLOCK:
            for worker in ("DC_WORKER", "AC_WORKER"):
                source = change(source, f".bin_rsp_ready(response_ready[{worker}]),\n        .bin_rsp_value, .bin_rsp_error,",
                                f".bin_rsp_ready(response_ready[{worker}]),\n"
                                "        .bin_rsp_value, .bin_rsp_error, .bin_rsp_pair, .bin_rsp_last,")
        staged[name] = source.encode()
    return staged


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("sources", nargs="+", type=Path)
    args = parser.parse_args()
    files = {}
    for name, expected in PINS.items():
        for root in args.sources:
            path = root / name
            if path.is_file() and (body := path.read_bytes()) and sha256(body).hexdigest() == expected:
                files[name] = body
                break
        else:
            raise ValueError(f"cannot locate exact original {name}")
    staged = replacements(files)
    args.output.mkdir(mode=0o700)
    for name, body in staged.items():
        (args.output / name).write_bytes(body)
        print(name, sha256(body).hexdigest())


if __name__ == "__main__":
    main()
