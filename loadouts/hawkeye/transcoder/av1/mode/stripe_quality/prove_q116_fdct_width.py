#!/usr/bin/env python3
"""Prove multiplier widths for q116 8-bit forward DCT_DCT at 16 and 32 pixels."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re

from prove_q116_idct_width import add, checked, extent, multiply, rounded, signed_bits


HERE = Path(__file__).resolve().parent
RTL = Path("codec-rtl/p1-stripe")
RESIDUAL = (-255, 255)
COMMON = {
    "av1_dct_schedule.svh": "df91af82f39df7bc93050078b51dd5e0865a6475b301eb2ee9790285f52e6b6b",
    "av1_fdct_square.sv": "74d28fb5cfdc114852eead23c023cb91ed8aed09336527c94088d28e6ef51275",
}
NARROW_CONTROL = {
    **COMMON,
    "av1_dct_square_core.sv": "ba6ad26d53cdfa214a7becc9f387f72446bd358fb8b7b5933705b1bada1b70c7",
    "av1_dct_line.sv": "a57babcec5c054c61a3b2177c3eda9436f0d67d7c8cf60bd36122d9f8526d247",
}
FORWARD_CUT = {
    **COMMON,
    "av1_dct_square_core.sv": "7eb423fdb5ff5b2e81b309e049891a6ad59677512bcfea8a61ffdfdcaf3eec39",
    "av1_dct_line.sv": "07773fdf61a774e093d9cd33984d08a8ca8da205080a967f394c8b0780dd5a10",
}
FORWARD_LINE = "5896a79c547a021493873dedca12946133e9a7d4bee4042c626f7ae880fd061c"


def file_bytes(project, expected):
    files = {name: (project / RTL / name).read_bytes() for name in expected}
    if {name: sha256(data).hexdigest() for name, data in files.items()} != expected:
        raise ValueError("paired q116 FDCT source has changed")
    return files


def schedule(text, size):
    pattern = re.compile(r"'\{(COPY|ADD|SUB|ROTATE), 5'd(\d+), 5'd(\d+), 1'b([01]), 6'd(\d+), 1'b([01]), 6'd(\d+)\}")
    section = re.search(rf"\bFWD_{size} \[0:(\d+)\]\[0:(\d+)\] = '\{{(.*?)\}};", text, re.S)
    stages, lanes = (int(section[index]) + 1 for index in (1, 2))
    operations = [(kind, *map(int, values)) for kind, *values in pattern.findall(section[3])]
    if stages != {16: 7, 32: 9}[size] or lanes != size or len(operations) != stages * lanes:
        raise ValueError(f"incomplete exact {size}-point forward schedule")
    return [operations[index:index + size] for index in range(0, len(operations), size)]


def cosine_table(text, shift):
    section = re.search(rf"\bCOS_{shift} \[0:63\] = '\{{(.*?)\}};", text, re.S)
    values = list(map(int, re.findall(r"15'sd(\d+)", section[1])))
    if len(values) != 64:
        raise ValueError(f"incomplete COS_{shift} table")
    return values


def pass_bounds(stages, cosine, shift, inputs):
    result = []
    for stage, operations in enumerate(stages):
        collected = {name: [] for name in (
            "multiplier_data", "multiplier_weight", "rotate_data", "rotate_weight",
            "products", "product_sums", "rotate_biased_sums", "linear_add_sub", "writeback",
        )}
        values = collected["writeback"]
        for kind, lane_a, lane_b, sign_a, index_a, sign_b, index_b in operations:
            a, b = inputs[lane_a], inputs[lane_b]
            wa, wb = (1 - 2 * sign_a) * cosine[index_a], (1 - 2 * sign_b) * cosine[index_b]
            collected["multiplier_data"].extend((a, b))
            collected["multiplier_weight"].extend((checked((wa, wa), 15, "cosine A"), checked((wb, wb), 15, "cosine B")))
            pa = checked(multiply(a, wa), 36, "signed product A")
            pb = checked(multiply(b, wb), 36, "signed product B")
            subtotal = checked(add(pa, pb), 36, "signed product sum")
            collected["products"].extend((pa, pb))
            collected["product_sums"].append(subtotal)
            if kind == "ROTATE":
                collected["rotate_data"].extend((a, b))
                collected["rotate_weight"].extend(((wa, wa), (wb, wb)))
                bias = 1 << (shift - 1)
                biased = checked(add(subtotal, (bias, bias)), 36, "rotation rounding add")
                collected["rotate_biased_sums"].append(biased)
                values.append(checked(tuple(endpoint >> shift for endpoint in biased), 20, "rotation writeback"))
            elif kind in {"ADD", "SUB"}:
                linear = checked(add(a, b if kind == "ADD" else multiply(b, -1)), 20, "signed modular add/subtract")
                collected["linear_add_sub"].append(linear)
                values.append(linear)
            else:
                values.append(a)
        result.append({"stage": stage, **{name: extent(values) if values else None for name, values in collected.items()}})
        inputs = values
    return result, inputs


def summary(stages):
    bounds = {name: extent([stage[name] for stage in stages if stage[name] is not None])
              for name in stages[0] if name != "stage"}
    return {"intervals": bounds, "signed_widths": {key: signed_bits(values) for key, values in bounds.items()}}


def proof(control, forward):
    file_bytes(control, NARROW_CONTROL)
    pinned = file_bytes(forward, FORWARD_CUT)
    stages_source = pinned["av1_dct_schedule.svh"].decode()
    line = (HERE / "av1_fdct_interleaved_line.sv").read_bytes()
    if sha256(line).hexdigest() != FORWARD_LINE or line not in pinned["av1_dct_line.sv"]:
        raise ValueError("forward staged butterfly differs from the proved implementation")
    sizes = {}
    columns = checked(multiply(RESIDUAL, 4), 20, "forward column input <<< 2 for both sizes")
    for size in (16, 32):
        ops = schedule(stages_source, size)
        column_mode, column_shift = (13, 2) if size == 16 else (12, 4)
        column, first = pass_bounds(ops, cosine_table(stages_source, column_mode), column_mode, [columns] * size)
        # The row input is one fixed vertical frequency across all columns. The
        # joint envelope covers every such row, allowing all column samples to vary.
        row_input = extent([rounded(interval, column_shift, 20, "scale_vector column rounding add") for interval in first])
        row, output = pass_bounds(ops, cosine_table(stages_source, 12), 12, [row_input] * size)
        sizes[size] = {"column_input": columns, "column_cosine_shift": column_mode,
                       "column_store_shift": column_shift, "row_input": row_input, "row_cosine_shift": 12,
                       "output": extent(output), "column_summary": summary(column), "row_summary": summary(row),
                       "column_stages": column, "row_stages": row}
    all_stages = [stage for data in sizes.values() for phase in ("column_stages", "row_stages") for stage in data[phase]]
    aggregate = summary(all_stages)
    if {key: aggregate["signed_widths"][key] for key in ("multiplier_data", "multiplier_weight")} != {
        "multiplier_data": 18, "multiplier_weight": 15,
    }:
        raise ValueError("expected proved signed 18×15 multiplier ports")
    return {"schema": "q116-fdct-signed-width-proof-v1", "scope": "8-bit pixel-minus-predictor square forward DCT_DCT",
            "narrow_control_sha256": NARROW_CONTROL, "forward_cut_sha256": FORWARD_CUT,
            "staged_forward_line_sha256": FORWARD_LINE, "residual_input": RESIDUAL,
            "all_modular_adds_and_rounds_proved_no_wrap": True, "aggregate": aggregate, "sizes": sizes}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("narrow_model_project", type=Path)
    parser.add_argument("forward_model_project", type=Path)
    args = parser.parse_args()
    print(json.dumps(proof(args.narrow_model_project, args.forward_model_project), indent=2))
