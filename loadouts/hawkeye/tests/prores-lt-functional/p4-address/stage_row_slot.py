#!/usr/bin/env python3
"""Decode the C6 row slot and its four addresses as the scaler token enters the stage."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

from stage import replace


WRITER = "codec-rtl/prores_half_nv12_bank2b.sv"
WRITER_SHA = "7a18ed36d346f84fcb8e83cda237b4161b63350e3fc9a30a6c5b6e78f37825e6"
BUFFER = "prepared/emif/hawkeye_pr_read_buffer.sv"
BUFFER_SHA = "a8ae6ca9062e71058ae5e8dc4284bf18ff85a721e623937f3e2595f84f25aa8a"
C6_BASE = "4ee8f66f67b50bc80fe0923d8b0b5e4b06e5d35484ff8e8e8305aca8581150b2"
BENCH_SHA = "7046ebac86340fea9b5bc3302283e8eac084530caf26d582ede2ce98b81933a5"


def candidate(writer):
    if sha256(writer).hexdigest() != WRITER_SHA:
        raise ValueError("expected the exact C6 packed NV12 writer")
    source = replace(writer.decode(), "    logic [LINE_BITS-1:0] stage_line;", """    // Two luma row groups and one UV group each use four line slots.
    logic [11:0] stage_slots;
    logic [1:0] ingress_group;
    assign ingress_group = input_uv ? 2'd2 : {1'b0, ingress_row[2]};""")
    source = replace(source, "                stage_line <= LINE_BITS'(ingress_offset >> 5);",
                     "                stage_slots <= 12'd1 << {ingress_group, ingress_offset[6:5]};")
    source = replace(source, """        logic [31:0] mask [16];
        logic [LINE_BITS-1:0] tag [16];
        logic [255:0] data [16];""", """        logic [31:0] mask [12];
        logic [LINE_BITS-1:0] tag [12];
        logic [255:0] data [12];""")
    source = replace(source, """        logic [1:0] sample;
        logic [1:0] row_group;
        logic [3:0] slot;
        logic [LINE_BITS-1:0] address;
        logic enabled, full;
        logic [31:0] next_mask;
        logic [255:0] merged;
        assign sample = 2'(bank) - stage_row[1:0];
        assign enabled = !stage_uv || sample < 2;
        assign row_group = stage_uv ? 2'd2 : {1'b0,stage_row[2]};
        assign slot = {row_group,stage_line[1:0]};
        assign address = stage_line + LINE_BITS'(60)*LINE_BITS'(sample);
        assign next_mask = mask[slot] | lane_mask;
        assign full = &next_mask;
        assign stage_collision[bank] = enabled &&
                 ((mask[slot] != 0 && tag[slot] != address) || |(mask[slot] & lane_mask) ||
                  (full && expected_line[row_group] != address));
        assign stage_blocked[bank] = enabled && full && completed_valid[bank];
        always_comb begin
            merged = data[slot];
            merged[stage_lane*8+:8] = stage_data[sample*8+:8];
        end""", """        logic [1:0] sample, ingress_sample;
        logic [1:0] row_group;
        logic [LINE_BITS-1:0] address;
        logic enabled, full;
        logic [31:0] active_mask, next_mask;
        logic [LINE_BITS-1:0] active_tag;
        logic [255:0] merged;
        logic [7:0] sample_byte;
        assign sample = 2'(bank) - stage_row[1:0];
        assign ingress_sample = 2'(bank) - ingress_row[1:0];
        assign enabled = !stage_uv || sample < 2;
        assign row_group = stage_uv ? 2'd2 : {1'b0,stage_row[2]};
        assign sample_byte = stage_data[sample*8+:8];
        // Register the full address on the same acceptance as the slot select.
        always_ff @(posedge clk)
            if (ingress_valid && ingress_take)
                address <= LINE_BITS'(ingress_offset >> 5) + LINE_BITS'(60)*LINE_BITS'(ingress_sample);
        assign next_mask = active_mask | lane_mask;
        assign full = &next_mask;
        assign stage_collision[bank] = enabled &&
                 ((active_mask != 0 && active_tag != address) || |(active_mask & lane_mask) ||
                  (full && expected_line[row_group] != address));
        assign stage_blocked[bank] = enabled && full && completed_valid[bank];
        always_comb begin
            active_mask = '0;
            active_tag = '0;
            merged = '0;
            for (int slot = 0; slot < 12; slot++) begin
                active_mask |= mask[slot] & {32{stage_slots[slot]}};
                active_tag |= tag[slot] & {LINE_BITS{stage_slots[slot]}};
                merged |= data[slot] & {256{stage_slots[slot]}};
            end
            merged[stage_lane*8+:8] = sample_byte;
        end""")
    source = replace(source, "                for (int i=0; i<16; i++) mask[i] <= 0;",
                     "                for (int i=0; i<12; i++) mask[i] <= 0;")
    source = replace(source, """                    mask[slot] <= full ? 32'd0 : next_mask;
                    tag[slot] <= address;
                    data[slot] <= merged;""", """                    for (int slot = 0; slot < 12; slot++) begin
                        if (stage_slots[slot]) begin
                            mask[slot] <= full ? 32'd0 : next_mask;
                            tag[slot] <= address;
                            data[slot][stage_lane*8+:8] <= sample_byte;
                        end
                    end""")
    return source.encode()


def checked_candidate(writer: bytes, row_receipt: Path) -> bytes:
    transformed = candidate(writer)
    receipt = json.loads(row_receipt.read_text())
    regression = Path(__file__).with_name("test_row_slot.py")
    expected = {"schema": 1, "base_id": C6_BASE, "physical_hardware": False, "cycle_match": True,
                "control_sha256": WRITER_SHA, "buffer_sha256": BUFFER_SHA, "original_bench_sha256": BENCH_SHA,
                "candidate_sha256": sha256(transformed).hexdigest(),
                "regression_sha256": sha256(regression.read_bytes()).hexdigest(),
                "frame_lines": 97200, "frame_bytes": 3110400, "fault_cases": 7, "interleaved_lines": 12}
    if (any(receipt.get(key) != value for key, value in expected.items()) or
            receipt.get("input_stall_cycles", 0) <= 0 or receipt.get("checked_cycles", 0) < 1036800):
        raise ValueError("row slot proof differs from the C6 writer, exact transform or directed regression")
    return transformed


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="exact C6 prores_half_nv12_bank2b.sv")
    parser.add_argument("output", type=Path, help="fresh transformed RTL file")
    args = parser.parse_args()
    transformed = candidate(args.control.read_bytes())
    with args.output.open("xb") as stream:
        stream.write(transformed)
