#!/usr/bin/env python3
"""Prepare the P1 PCIe upload and Bank A return timing cuts."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path


H2C = "prepared/native_dma/hawkeye_dma_h2c.sv"
EMIF = "prepared/emif/hawkeye_codec_emif.sv"
B_RESPONSE_BRIDGE = "codec-rtl/surface_axi_clock_bridge.sv"
B_RESPONSE_PARENT = "8f4367caafb4ebd572ef2fb5fef38f0eb69432f7a4ef4c78af27c99eef0e4d9d"
READBACK_BATCH = "prepared/emif/hawkeye_emif_batch.sv"
READBACK_PARENT = "94eeebdcc6fbaaccac4e388f0f21fa5a70e142eaf186ea193625118aa8cf7ee4"
CONTROL = {
    H2C: "fc7113a79e4b5370373e8e0c9a25a65b78cabe513438dc4a2d0f4300f5bd6f2e",
    EMIF: "6b6f5015fd8b9ff3cb9b02bc1b1583b3b4d23b0c828b2a8f9c62071a9bb55dd5",
}
UPLOAD_DRAIN = """                RECEIVE_DRAIN: begin
                    // Stage the next host range while the current write data drains.
                    // STORE still owns the slot until all responses retire.
                    next_source_line <= next_source_line + {55'd0, issued_request_lines};
                    padded_left <= padded_left - {23'd0, issued_request_lines, 5'd0};
                    state <= STORE;
                end"""
UPLOAD_PROGRESS = """                                next_source_line <= next_source_line + {55'd0, issued_request_lines};
                                padded_left <= padded_left - {23'd0, issued_request_lines, 5'd0};
"""
BANK_A_CONTROL = """    assign a_idle = a_command_empty && a_address_buffer_empty && a_bridge_idle && a_read_buffer_empty;
    hawkeye_pr_read_buffer #(.PARITY_STORAGE(1'b1)) a_read_buffer (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n),
        .input_valid(a_bridge_rvalid), .input_ready(a_bridge_rready),
        .input_payload({a_bridge_rlast, a_bridge_rresp, a_bridge_rid, a_bridge_rdata}),
        .output_valid(a_rvalid), .output_ready(a_rready),
        .output_payload({a_rlast, a_rresp, a_rid, a_rdata}),
        .empty(a_read_buffer_empty)
    );
"""
BANK_A_TIMING_CUT = """    wire a_read_valid, a_read_ready, a_return_empty;
    wire [265:0] a_read_payload;
    assign a_idle = a_command_empty && a_address_buffer_empty && a_bridge_idle &&
                    a_read_buffer_empty && a_return_empty;
    hawkeye_pr_read_buffer #(.PARITY_STORAGE(1'b1)) a_read_buffer (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n),
        .input_valid(a_bridge_rvalid), .input_ready(a_bridge_rready),
        .input_payload({a_bridge_rlast, a_bridge_rresp, a_bridge_rid, a_bridge_rdata}),
        .output_valid(a_read_valid), .output_ready(a_read_ready),
        .output_payload(a_read_payload),
        .empty(a_read_buffer_empty)
    );

    // Register the selected bank before its data crosses into the codec FIFO.
    hawkeye_pr_read_buffer a_return_stage (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n),
        .input_valid(a_read_valid), .input_ready(a_read_ready), .input_payload(a_read_payload),
        .output_valid(a_rvalid), .output_ready(a_rready),
        .output_payload({a_rlast, a_rresp, a_rid, a_rdata}),
        .empty(a_return_empty)
    );
"""
B_RESPONSE_CONTROL = """    // The 32-entry store keeps this narrow response CDC in dual-clock RAM.
    surface_axi_channel #(.WIDTH(9), .DEPTH(32)) b (.s_clk(memory_clk),.s_rst(memory_rst),.s_valid(bvalid),.s_ready(bready),.s_data({bid,bresp}),
"""
B_RESPONSE_CUT = """    wire b_cdc_valid, b_cdc_ready;
    wire [8:0] b_cdc_response;
    // Stage the memory-side ID and response before they publish a CDC write.
    hawkeye_pr_read_buffer #(.WIDTH(9), .PARITY_STORAGE(1'b1)) b_return_stage (
        .clk(memory_clk), .reset_n(!memory_rst),
        .input_valid(bvalid), .input_ready(bready), .input_payload({bid,bresp}),
        .output_valid(b_cdc_valid), .output_ready(b_cdc_ready),
        .output_payload(b_cdc_response), .empty()
    );
    // The 32-entry store keeps this narrow response CDC in dual-clock RAM.
    surface_axi_channel #(.WIDTH(9), .DEPTH(32)) b (.s_clk(memory_clk),.s_rst(memory_rst),.s_valid(b_cdc_valid),.s_ready(b_cdc_ready),.s_data(b_cdc_response),
"""


def digest(data):
    return sha256(data).hexdigest()


def replace(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"expected one timing source site for {before.strip().splitlines()[0]}")
    return source.replace(before, after)


def transport_sources(project):
    manifest = json.loads((project / "preparation.json").read_text())["direct_files"]
    original = {}
    for name, expected in CONTROL.items():
        source = (project / name).read_bytes()
        if manifest.get(name) != expected or digest(source) != expected:
            raise ValueError(f"the q116 transport source differs at {name}")
        original[name] = source.decode()
    upload = replace(original[H2C], "                RECEIVE_DRAIN: state <= STORE;", UPLOAD_DRAIN)
    return {
        H2C: replace(upload, UPLOAD_PROGRESS, "").encode(),
        EMIF: replace(original[EMIF], BANK_A_CONTROL, BANK_A_TIMING_CUT).encode(),
    }


def checked_parent(project, name, expected):
    source = (project / name).read_bytes()
    manifest = json.loads((project / "preparation.json").read_text())["direct_files"]
    if manifest.get(name) != expected or digest(source) != expected:
        raise ValueError(f"the q116 transport source differs at {name}")
    return source.decode()


def response_sources(project):
    source = checked_parent(project, B_RESPONSE_BRIDGE, B_RESPONSE_PARENT)
    return {B_RESPONSE_BRIDGE: replace(source, B_RESPONSE_CONTROL, B_RESPONSE_CUT).encode()}


def readback_sources(project):
    source = checked_parent(project, READBACK_BATCH, READBACK_PARENT)
    source = replace(source, "    logic verification_pending;", """    logic verification_pending, verify_operands_valid;
    logic [INDEX_BITS-1:0] verify_operands_index;
    (* preserve *) logic [255:0] verify_expected, verify_actual;
    (* preserve *) logic [31:0] verify_keep;""")
    source = replace(source, """    // Only verification_pending and verified_index retire a readback.
    // Sample the compare result every cycle to keep the return qualifier
    // out of the wide data-register enables.
    always_ff @(posedge clk) begin
        verified_index <= head_index;
        for (int group = 0; group < 4; group++) begin
            mismatch_groups[group] <= group_mismatch(data_pool[head_index][group*64 +: 64],
                aligned_read[group*64 +: 64], keep_pool[head_index][group*8 +: 8]);
        end
    end""", """    // Select the ordered readback operands before the comparison. Capture
    // unconditionally so the qualified return does not drive wide enables.
    always_ff @(posedge clk) begin
        verify_operands_index <= head_index;
        verify_expected <= data_pool[head_index];
        verify_actual <= aligned_read;
        verify_keep <= keep_pool[head_index];
        verified_index <= verify_operands_index;
        for (int group = 0; group < 4; group++) begin
            mismatch_groups[group] <= group_mismatch(verify_expected[group*64 +: 64],
                verify_actual[group*64 +: 64], verify_keep[group*8 +: 8]);
        end
    end""")
    source = replace(source, "            verification_pending <= 0;",
                     "            verify_operands_valid <= 0;\n            verification_pending <= 0;")
    source = replace(source,
                     "            verification_pending <= state == READBACK && verification_arrived && verify_head < verify_tail;",
                     "            verify_operands_valid <= state == READBACK && verification_arrived && verify_head < verify_tail;\n"
                     "            verification_pending <= verify_operands_valid;")
    source = replace(source, "!command_valid && !return_valid && !verification_pending;",
                     "!command_valid && !return_valid && !verify_operands_valid && !verification_pending;")
    source = replace(source, "if (send == count && verify_head == verify_tail && !verification_pending) begin",
                     "if (send == count && verify_head == verify_tail && !verify_operands_valid && !verification_pending) begin")
    return {READBACK_BATCH: source.encode()}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("parent_project", type=Path)
    parser.add_argument("overlay", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--b-response", action="store_true", help="stage the Bank A B channel cut")
    modes.add_argument("--readback-operands", action="store_true", help="stage the Bank A comparator operands")
    args = parser.parse_args()
    if args.b_response:
        sources = response_sources(args.parent_project)
    elif args.readback_operands:
        sources = readback_sources(args.parent_project)
    else:
        sources = transport_sources(args.parent_project)
    args.overlay.mkdir()
    for name, data in sources.items():
        destination = args.overlay / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    print(json.dumps({name: digest(data) for name, data in sources.items()}, indent=2))


if __name__ == "__main__":
    main()
