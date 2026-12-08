#!/usr/bin/env python3
"""Stage one write port per conflict-free AV1 transpose bank."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path


SOURCE_SHA256 = "b737c1cb175c0645b094ae68f961c73a6aa130c35e3e72a6db7c2f4a2638342d"


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError("expected one AV1 transpose bank definition")
    return source.replace(before, after)


def candidate(original):
    if sha256(original).hexdigest() != SOURCE_SHA256:
        raise ValueError("expected the source-pinned AV1 square transform")
    source = replace(original.decode(), "        value_t storage [0:SIZE-1];\n        address_t vector_address, vector_lane, capture_lane;",
                     """        // CAPTURE, WRITE_VECTOR, and the read phases are mutually exclusive.
        // One selected address and value let the fitter infer a RAM write port.
        (* ramstyle = "M20K, no_rw_check" *) value_t storage [0:SIZE-1];
        address_t vector_address, vector_lane, capture_lane;
        address_t write_address;
        value_t write_data;
        logic capture_write, vector_write;""")
    source = replace(source, """        always_ff @(posedge clk) begin
            if (phase == READ_VECTOR || phase == READ_OUTPUT) bank_read[bank] <= storage[vector_address];
            if (in_ready && in_valid && capture_lane < address_t'(4)) begin
                storage[address_t'(group + capture_lane)] <= captured[capture_lane[1:0]];
            end else if (phase == WRITE_VECTOR && line_valid) begin
                storage[vector_address] <= scale_vector(line_output[vector_lane], is_column);
            end
        end""", """        assign capture_write = in_ready && in_valid && capture_lane < address_t'(4);
        assign vector_write = phase == WRITE_VECTOR && line_valid;
        assign write_address = capture_write ? address_t'(group + capture_lane) : vector_address;
        assign write_data = capture_write ? captured[capture_lane[1:0]] : scale_vector(line_output[vector_lane], is_column);

        always_ff @(posedge clk) begin
            if (phase == READ_VECTOR || phase == READ_OUTPUT) bank_read[bank] <= storage[vector_address];
            if (capture_write || vector_write) storage[write_address] <= write_data;
        end""")
    return source.encode()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = candidate(args.source.read_bytes())
    with args.output.open("xb") as output:
        output.write(data)
