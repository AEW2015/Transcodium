#!/usr/bin/env python3
"""Prepare an experimental shallow AV1 coefficient-context memory."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path


EVENTS_SHA256 = "4f572d5183bf505e47bb58324620b6e6bf6903a0be7fb9c83ed500be63bb987e"
CHANGES = (
    ("    logic [ADDR_BITS-1:0] write_address;",
     """    logic [1:0] current_diagonal, near_diagonal, far_diagonal;
    logic [1:0] write_diagonal, read_near, read_far;
    logic new_diagonal;"""),
    ("    assign write_address = {coeff_y[LOG_SIZE-1:0], coeff_x[LOG_SIZE-1:0]};",
     """    // Reverse zigzag visits only one new diagonal at a time. Distance-one
    // neighbors read the previous diagonal and distance-two reads the oldest.
    assign write_diagonal = first_coeff ? 2'd0 : new_diagonal ? far_diagonal : current_diagonal;
    assign read_near = new_diagonal ? current_diagonal : near_diagonal;
    assign read_far = new_diagonal ? near_diagonal : far_diagonal;

    always_ff @(posedge clk) begin
        if (take_coeff && good_coeff && stage != DISCARD) begin
            if (first_coeff) begin
                current_diagonal <= 2'd0;
                near_diagonal <= 2'd2;
                far_diagonal <= 2'd1;
            end else if (new_diagonal) begin
                current_diagonal <= far_diagonal;
                near_diagonal <= current_diagonal;
                far_diagonal <= near_diagonal;
            end
            if (coeff_x[0] ^ coeff_y[0])
                new_diagonal <= coeff_y == 0 || coeff_x == EDGE;
            else
                new_diagonal <= coeff_y == EDGE || coeff_x == 0;
        end
    end"""),
    ("""    // The stencil needs five read ports. Mirroring preserves single-read RAM
    // inference on Arria. Every in-range neighbor precedes the current reverse
    // scan transfer, so an EOB bound excludes stale data without clearing RAM.""",
     """    // Each tap holds the same three-diagonal ring with its own read address.
    // Keep the EOB bound to exclude stale locations in the first diagonal."""),
    ("""        logic [3:0] magnitudes [0:SIZE*SIZE-1];
        logic [ADDR_BITS-1:0] read_address;""",
     """        logic [3:0] magnitudes [0:3*SIZE-1];
        logic [LOG_SIZE+1:0] read_address;"""),
    ("""        assign read_address = {neighbor_y[tap][LOG_SIZE-1:0], neighbor_x[tap][LOG_SIZE-1:0]};""",
     """        assign read_address = {(DX + DY == 1) ? read_near : read_far, neighbor_x[tap][LOG_SIZE-1:0]};"""),
    ("""                magnitudes[write_address] <= input_magnitude > 15 ? 4'd15 : input_magnitude[3:0];""",
     """                magnitudes[{write_diagonal, coeff_x[LOG_SIZE-1:0]}] <=
                    input_magnitude > 15 ? 4'd15 : input_magnitude[3:0];"""),
)


def stage(source):
    original = source.read_bytes()
    if sha256(original).hexdigest() != EVENTS_SHA256:
        raise ValueError("the verified q116 coefficient events source differs")
    text = original.decode()
    for before, after in CHANGES:
        if text.count(before) != 1:
            raise ValueError(f"ambiguous coefficient context site at {before.splitlines()[0]}")
        text = text.replace(before, after)
    return text.encode()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = stage(args.source)
    with args.output.open("xb") as output:
        output.write(result)
    print(sha256(result).hexdigest())


if __name__ == "__main__":
    main()
