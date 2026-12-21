#!/usr/bin/env python3
"""Generate the eight-client ordered DDR arbiter from the verified four-client RTL."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path


HERE = Path(__file__).resolve().parent
CONTROL = "avc_uhd_packed_reference_arbiter4"
CONTROL_SHA256 = "341e0985f4a52bba3c18a4cc038e4022e4455d4b392ed25bb9feec7b7d23404c"
ARBITER = "avc_uhd_packed_reference_arbiter8"
LANES = 8
CREDITS_PER_LANE = 4
DEPTH = LANES * CREDITS_PER_LANE


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"expected one pinned source anchor: {old!r}")
    return text.replace(old, new)


def source():
    original = (HERE / f"{CONTROL}.sv").read_bytes()
    if sha256(original).hexdigest() != CONTROL_SHA256:
        raise ValueError("the original four-client arbiter differs from its tested source")
    ports, body = original.decode().split(");\n", 1)
    ports = replace(ports, CONTROL, ARBITER)
    ports = replace(ports, "// Four ordered DDR read clients", "// Eight ordered DDR read clients")
    ports = replace(ports, "[4:0] outstanding_reads", "[5:0] outstanding_reads")
    ports = ports.replace("[3:0]", "[7:0]")

    declaration = """    logic [1:0] tags [0:15];
    logic [3:0] read_pointer, write_pointer;
    logic [2:0] lane_credits [0:3];
    logic [1:0] next_grant, held_lane, grant_lane, return_lane;
    logic [3:0] assigned_slices, finished_slices;"""
    body = replace(body, declaration, """    logic [2:0] tags [0:31];
    logic [4:0] read_pointer, write_pointer;
    logic [2:0] lane_credits [0:7];
    logic [1:0] next_lane [0:1];
    logic next_group, grant_group;
    logic [2:0] held_lane, grant_lane, return_lane;
    logic [7:0] assigned_slices, finished_slices, eligible;
    logic [1:0] group_valid;
    logic [1:0][1:0] group_lane;""")
    body = replace(body, "(outstanding_reads < 16 || retire);", "(outstanding_reads < 32 || retire);")
    old_grant = """    always_comb begin
        grant_valid = !reset && held_valid;
        grant_lane = held_valid ? held_lane : next_grant;
        for (int offset = 0; offset < 4; offset++) begin
            logic [1:0] lane;
            lane = next_grant + 2'(offset);
            if (!grant_valid && may_grant && assigned_slices[lane] && !finished_slices[lane] && client_read_valid[lane] &&
                (lane_credits[lane] < 4 || (retire && return_lane == lane))) begin
                grant_valid = 1'b1;
                grant_lane = lane;
            end
        end
"""
    body = replace(body, old_grant, """    for (genvar lane = 0; lane < 8; lane++) begin : available
        assign eligible[lane] = assigned_slices[lane] && !finished_slices[lane] && client_read_valid[lane] &&
                                (lane_credits[lane] < 4 || (retire && return_lane == 3'(lane)));
    end

    // Search each four-lane group in parallel. Advance only the group and
    // local pointer of the accepted command, including a held command.
    for (genvar group = 0; group < 2; group++) begin : select_local
        always_comb begin
            group_valid[group] = 1'b0;
            group_lane[group] = next_lane[group];
            for (int offset = 0; offset < 4; offset++) begin
                logic [1:0] lane;
                lane = next_lane[group] + 2'(offset);
                if (!group_valid[group] && eligible[{1'(group), lane}]) begin
                    group_valid[group] = 1'b1;
                    group_lane[group] = lane;
                end
            end
        end
    end

    always_comb begin
        grant_group = group_valid[next_group] ? next_group : !next_group;
        grant_valid = !reset && (held_valid || (may_grant && group_valid[grant_group]));
        grant_lane = held_valid ? held_lane : {grant_group, group_lane[grant_group]};
""")
    body = replace(body, "            next_grant <= '0;",
                   "            next_lane <= '{default: '0};\n            next_group <= 1'b0;")
    body = replace(body, "                next_grant <= grant_lane + 1'b1;",
                   "                next_lane[grant_lane[2]] <= grant_lane[1:0] + 1'b1;\n"
                   "                next_group <= !grant_lane[2];")
    body = replace(body, "            for (int lane = 0; lane < 4; lane++) begin\n"
                         "                case ({issue && grant_lane == 2'(lane), retire && return_lane == 2'(lane)})",
                   "            for (int lane = 0; lane < 8; lane++) begin\n"
                   "                case ({issue && grant_lane == 3'(lane), retire && return_lane == 3'(lane)})")
    return (ports + ");\n" + body).encode()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="fresh file for the generated eight-client SystemVerilog")
    args = parser.parse_args()
    with args.output.open("xb") as stream:
        stream.write(source())
