#!/usr/bin/env python3
"""Stage a registered chroma residual at the f49 forward transform boundary."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path


BASE = "f49cd40b0740a10f9d8fc1098ea36bfd285bbd63bd48e1b6bbd9835cedd8b559"
FOLDER = Path("codec-rtl/p1-stripe")
CORE = FOLDER / "av1_dct_square_core.sv"
WRAPPER = FOLDER / "av1_fdct_square.sv"
CONTROLS = {
    CORE: "a1d99e950c47688fd752d171f3ce824642ebdf3626de2093bb260d191afbf853",
    WRAPPER: "14ef4bf32f11e2f9ca9a792c732aeefef52a5f122544bd79b434dae099273fc8",
}


def digest(data):
    return sha256(data).hexdigest()


def change(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one exact f49 forward capture anchor {old!r}")
    return source.replace(old, new)


def register_capture(data):
    text = data.decode()
    text = change(text, "    parameter bit PROVEN_8BIT_RESIDUAL = 1'b0",
                  "    parameter bit PROVEN_8BIT_RESIDUAL = 1'b0,\n    parameter bit REGISTER_CHROMA_CAPTURE = 1'b0")
    text = change(text, "    assign in_ready = !rst && phase == CAPTURE;", """    wire capture_ready = !rst && phase == CAPTURE;
    logic capture_valid;
    logic signed [20:0] capture_data [0:3];

    if (REGISTER_CHROMA_CAPTURE) begin : chroma_capture
        (* preserve, dont_retime *) logic signed [8:0] residual_q [0:3];
        logic pending;
        wire pending_last = pending && line == LAST_LINE && group == LAST_GROUP;

        // The final pending group owns this block's input credit. Hold the
        // next block until its predecessor has left through SEND_OUTPUT, so
        // the quantizer captures each block's header on the right first beat.
        assign in_ready = capture_ready && !pending_last;
        assign capture_valid = pending;
        always_ff @(posedge clk) begin
            if (rst) pending <= 1'b0;
            else if (capture_ready) pending <= in_valid && in_ready;
        end
        // Capture all four signed residuals before the distributed write mux.
        // Invalid register contents are hidden by the pending bit.
        for (genvar lane = 0; lane < 4; ++lane) begin : lanes
            always_ff @(posedge clk)
                if (capture_ready) residual_q[lane] <= in_data[lane][8:0];
            assign capture_data[lane] = 21'(residual_q[lane]);
        end
        initial begin
            if (SIZE != 16 || INVERSE || !PROVEN_8BIT_RESIDUAL)
                $fatal(1, "registered chroma capture requires forward sixteen-point pixel residuals");
        end
    end else begin : direct_capture
        assign in_ready = capture_ready;
        assign capture_valid = in_valid;
        assign capture_data = in_data;
    end""")
    text = change(text, "clip_input(in_data[lane])", "clip_input(capture_data[lane])")
    text = change(text, "capture_write = in_ready && in_valid", "capture_write = capture_ready && capture_valid")
    text = change(text, "            CAPTURE: if (in_valid)", "            CAPTURE: if (capture_valid)")
    return text.encode()


def sources(project):
    preparation = json.loads((project / "preparation.json").read_bytes())
    if preparation["expected_base_id"] != BASE:
        raise ValueError("the chroma capture overlay requires the f49 paired base")
    control = {name: (project / name).read_bytes() for name in CONTROLS}
    if any(digest(body) != CONTROLS[name] or CONTROLS[name] != preparation["direct_files"][str(name)]
           for name, body in control.items()):
        raise ValueError("the f49 transform sources differ from the sealed preparation")
    wrapper = change(control[WRAPPER].decode(), ".PROVEN_8BIT_RESIDUAL(1'b1)",
                     ".PROVEN_8BIT_RESIDUAL(1'b1), .REGISTER_CHROMA_CAPTURE(SIZE == 16)")
    return {CORE: register_capture(control[CORE]), WRAPPER: wrapper.encode()}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    candidate = sources(args.project)
    args.output.mkdir(mode=0o700)
    for name, data in candidate.items():
        (args.output / name.name).write_bytes(data)
        print(name, digest(data))
