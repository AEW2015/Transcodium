#!/usr/bin/env python3
"""Bound both q116 inverse DCT passes over every clipped signed-16 input."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
SCHEDULE = HERE.parents[1] / "quality/av1_dct_schedule.svh"
LINE = HERE / "av1_idct_interleaved_line.sv"
RTL_PATH = "codec-rtl/p1-stripe"
SIGNED16 = (-32768, 32767)
SOURCE_SHA = {
    "av1_dct_schedule.svh": "df91af82f39df7bc93050078b51dd5e0865a6475b301eb2ee9790285f52e6b6b",
    "av1_dct_square_core.sv": "ba6ad26d53cdfa214a7becc9f387f72446bd358fb8b7b5933705b1bada1b70c7",
    "av1_dct_line.sv": "ea6972f6aee0c36bf3c9af8bb95ff4e6e311b0efd3691cf10543b5ddc48a5108",
}
LINE_SHA = "742ba88269d6c3c004f0c9300bdb704bce9e2d0a3311962a90bbc4abda46a65f"


def signed_bits(interval):
    low, high = interval
    return max(high, ~low, 0).bit_length() + 1


def checked(interval, width, label):
    if signed_bits(interval) > width:
        raise ValueError(f"{label} can overflow signed {width} bits: {interval}")
    return interval


def extent(intervals):
    return min(low for low, _ in intervals), max(high for _, high in intervals)


def add(a, b):
    return a[0] + b[0], a[1] + b[1]


def multiply(interval, weight):
    return tuple(sorted((interval[0] * weight, interval[1] * weight)))


def rounded(interval, shift, width, label):
    bias = 1 << (shift - 1)
    biased = checked(add(interval, (bias, bias)), width, label)
    return tuple(endpoint >> shift for endpoint in biased)


def butterfly(text, size):
    section = re.search(rf"\bINV_{size} \[0:(\d+)\]\[0:(\d+)\] = '\{{(.*?)\}};", text, re.S)
    stages, lanes = (int(section[index]) + 1 for index in (1, 2))
    operation = re.compile(r"'\{(COPY|ADD|SUB|ROTATE), 5'd(\d+), 5'd(\d+), 1'b([01]), 6'd(\d+), 1'b([01]), 6'd(\d+)\}")
    rows = [(kind, *map(int, fields)) for kind, *fields in operation.findall(section[3])]
    if len(rows) != stages * lanes or lanes != size or stages != {16: 7, 32: 9}[size]:
        raise ValueError(f"incomplete inverse schedule for {size}")
    return [rows[start:start + size] for start in range(0, len(rows), size)]


def pass_bounds(stages, cosine, initial):
    inputs = initial
    result = []
    for stage, entries in enumerate(stages, 1):
        bounds, multipliers, weights, rotated_inputs, products, sums, linear = [], [], [], [], [], [], []
        for kind, lane_a, lane_b, sign_a, index_a, sign_b, index_b in entries:
            a, b = inputs[lane_a], inputs[lane_b]
            wa, wb = (1 - 2 * sign_a) * cosine[index_a], (1 - 2 * sign_b) * cosine[index_b]
            multipliers.extend((a, b))
            weights.extend((wa, wb))
            pa = checked(multiply(a, wa), 36, "DSP product A")
            pb = checked(multiply(b, wb), 36, "DSP product B")
            subtotal = checked(add(pa, pb), 36, "DSP sum")
            products.extend((pa, pb))
            sums.append(subtotal)
            if kind == "ROTATE":
                rotated_inputs.extend((a, b))
                bounds.append(checked(rounded(subtotal, 12, 36, "DSP rounding add"), 20, "rotation writeback"))
            elif kind in {"ADD", "SUB"}:
                raw = checked(add(a, b if kind == "ADD" else multiply(b, -1)), 20, "butterfly add/subtract")
                linear.append(raw)
                bounds.append(tuple(min(SIGNED16[1], max(SIGNED16[0], value)) for value in raw))
            else:
                bounds.append(a)
        result.append({"stage": stage, "multiplier_inputs": extent(multipliers), "weights": (min(weights), max(weights)),
                       "rotation_inputs": extent(rotated_inputs) if rotated_inputs else None,
                       "products": extent(products), "sums": extent(sums), "preclip_add_sub": extent(linear) if linear else None,
                       "writeback": extent(bounds)})
        inputs = bounds
    return result, inputs


def proof(project):
    files = {name: (project / RTL_PATH / name).read_bytes() for name in SOURCE_SHA}
    if {name: sha256(data).hexdigest() for name, data in files.items()} != SOURCE_SHA:
        raise ValueError("paired q116 RTL has changed; recheck its signed arithmetic before reusing this proof")
    line = LINE.read_bytes()
    if sha256(line).hexdigest() != LINE_SHA or line not in files["av1_dct_line.sv"] or SCHEDULE.read_bytes() != files[SCHEDULE.name]:
        raise ValueError("staged inverse implementation or schedule differs from the proof sources")
    text = files[SCHEDULE.name].decode()
    block = re.search(r"\bCOS_12 \[0:63\] = '\{(.*?)\};", text, re.S)
    cosine = list(map(int, re.findall(r"15'sd(\d+)", block[1])))
    if len(cosine) != 64:
        raise ValueError("incomplete signed cosine table")
    sizes = {}
    for size in (16, 32):
        stages = butterfly(text, size)
        first, rows = pass_bounds(stages, cosine, [SIGNED16] * size)
        # Any column can be selected, so give each row position the envelope across all row output lanes.
        second_input = extent([rounded(item, 2, 20, "row rounding add") for item in rows])
        second, columns = pass_bounds(stages, cosine, [second_input] * size)
        final = [rounded(item, 4, 20, "column rounding add") for item in columns]
        sizes[size] = {"row_input": SIGNED16, "row": first, "column_input": second_input, "column": second,
                       "column_output_scaled": extent(final)}
    stages = [stage for size in sizes.values() for name in ("row", "column") for stage in size[name]]
    maximums = {key: extent([stage[key] for stage in stages if stage[key] is not None])
                for key in ("multiplier_inputs", "weights", "rotation_inputs", "products", "sums", "preclip_add_sub", "writeback")}
    return {"schema": "q116-idct-signed-width-proof-v1", "paired_sources_sha256": SOURCE_SHA,
            "inverse_line_sha256": LINE_SHA, "envelopes": maximums,
            "signed_bits": {key: signed_bits(value) for key, value in maximums.items()}, "sizes": sizes}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    print(json.dumps(proof(args.project), indent=2))
