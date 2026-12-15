"""Fold each forward/inverse butterfly multiplier pair into one DSP.

The recon_plane scheduler drains each transform before changing direction.
Match mirrored stages of the known generated libaom RTL, retaining its
rounding, saturation, add/subtract order and valid-pipeline latency.
"""
import hashlib
from pathlib import Path
import re

ASSET_SHA = "8f455750457d68ee217b5afd5b652d23a63da29a4ddf42d6d98e941261668654"
PRODUCTS = re.compile(
    r'    \(\* use_dsp = "yes" \*\) logic signed \[32:0\] (m(\d+)_(\d+))a, \1b;\n'
    r'    always_ff @\(posedge clk\) begin \1a <= (s\d+\[\d+\]) \* ([^;]+); '
    r'\1b <= (s\d+\[\d+\]) \* ([^;]+); end\n')


def merge(source, n):
    # Forward and inverse rotations occur in reverse order. Sharing only
    # products leaves each stage's registered arithmetic bit-exact.
    last = 7 if n == 16 else 5
    lanes = {}
    result = [f"""
module shared_dct{n}(
    input logic clk, reset, inverse, cos12, f_in_valid, i_in_valid,
    input logic signed [17:0] f_samples [0:{n-1}], i_samples [0:{n-1}],
    output logic f_out_valid, i_out_valid,
    output logic signed [17:0] f_result [0:{n-1}], i_result [0:{n-1}]
);"""]
    bodies = []
    for kind in ("f", "i"):
        body = source.split(f"module av1_{kind}dct{n}_pipe(", 1)[1].split("endmodule", 1)[0]
        clamp, body = body.split("endfunction", 1)
        if kind == "i":
            result.append("    function" + clamp.split("function", 1)[1] + "endfunction")
        for _, stage, lane, x, a, y, b in PRODUCTS.findall(body):
            idx = int(stage) if kind == "f" else last+1-int(stage)
            lanes.setdefault((idx, int(lane)), {})[kind] = [(x, a), (y, b)]
        body = PRODUCTS.sub("", body)
        body = re.sub(r'\b(s\d+|samples|result|hold\d+_\d+|valid_pipe|in_valid|out_valid)\b',
                      kind + r'_\1', body)
        if kind == "i":
            body = re.sub(r'\bm(\d+)_', lambda m: f"m{last+1-int(m[1])}_", body)
        bodies.append(body)
    if len(lanes) != (26 if n == 16 else 10):
        raise ValueError("Unexpected AV1 rotation count")
    products = []
    for (stage, lane), pair in sorted(lanes.items()):
        for suffix, (x, a), (y, b) in zip("ab", pair["f"], pair["i"]):
            name = f"m{stage}_{lane}{suffix}"
            result.append(f'    (* use_dsp = "yes" *) logic signed [32:0] {name};')
            products.append(f"""    wire signed [17:0] {name}_x = inverse ? i_{y} : f_{x};
    wire signed [14:0] {name}_c = inverse ? {b} : {a};
    always_ff @(posedge clk) {name} <= {name}_x * {name}_c;""")
    return "\n".join(result + bodies + products + ["endmodule\n"])


def stage(out: Path, assets: Path):
    source = (assets / "generated_dct.sv").read_bytes()
    if hashlib.sha256(source).hexdigest() != ASSET_SHA:
        raise ValueError("Unexpected libaom DCT generator output")
    recon = out / "rtl/common/av1_recon_plane.sv"
    text = recon.read_text()
    start = text.index("    if (N == 16) begin : luma")
    end = text.index("    for (genvar lane", start)
    shared = """    // The last valid output is consumed before phase changes.
    wire inverse = phase == INV_ROW || phase == INV_COL;
    wire forward = phase == FWD_COL || phase == FWD_ROW;
    if (N == 16) begin : luma
        shared_dct16 dct(clk, reset, inverse, phase == FWD_ROW,
            read_valid && forward, read_valid && inverse,
            fwd_in, inv_in, fwd_valid, inv_valid, fwd_out, inv_out);
    end else begin : chroma
        shared_dct8 dct(clk, reset, inverse, 1'b0,
            read_valid && forward, read_valid && inverse,
            fwd_in, inv_in, fwd_valid, inv_valid, fwd_out, inv_out);
    end

"""
    text = text[:start] + shared + text[end:]
    text += "\n// Derived from generated_dct.sv (pinned libaom) via share_dct.py.\n"
    recon.write_text(text + merge(source.decode(), 16) + merge(source.decode(), 8))
