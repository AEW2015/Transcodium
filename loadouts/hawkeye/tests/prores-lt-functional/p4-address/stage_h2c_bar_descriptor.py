#!/usr/bin/env python3
"""Pipeline posted writes to the H2C BAR descriptor, forwarding same-edge readback."""

import json
from pathlib import Path

from stage import replace
from stage_c2h_ar import digest


HERE = Path(__file__).resolve().parent
PARENT = "4e0730f48bfba6b393c51631c328295a65421f4b8c31551a5922d3bc46b28a34"
SOURCE = "prepared/native_dma/hawkeye_dma_h2c_bar.sv"
CONTROL_SHA = "ae5a0530ae9f7c0b016fdbfdde970c0f2a5ba429df491bd65da33e85da6522b2"
PROOF = HERE / "c8-h2c-bar-descriptor-directed.json"


def candidate(original):
    if digest(original) != CONTROL_SHA:
        raise ValueError("expected the exact 4e0730 P4 H2C BAR source")
    source = original.decode()
    anchor = "    logic [2:0] final_status;\n"
    source = replace(source, anchor, anchor + """
    localparam int WRITE_HOST_LO = 0, WRITE_HOST_HI = 1, WRITE_SPAN = 2,
                   WRITE_LENGTH = 3, WRITE_TARGET = 4;
    (* preserve, dont_retime *) logic [4:0] descriptor_write;
    (* preserve, dont_retime *) logic [31:0] descriptor_data;
    (* preserve, dont_retime *) logic clear_host_descriptor;
    logic [63:0] stored_host_base;
    logic [31:0] stored_host_span, stored_length, stored_target;
    wire host_ack = bar_write && bar_address == ACK && bar_writedata == 1;

    // The posted write and its data are visible immediately through forwarding.
    // The backing words only use local registered write and ACK selectors.
    assign cmd_host_base[31:0] = descriptor_write[WRITE_HOST_LO] ? descriptor_data :
                                 (clear_host_descriptor ? 32'd0 : stored_host_base[31:0]);
    assign cmd_host_base[63:32] = descriptor_write[WRITE_HOST_HI] ? descriptor_data :
                                  (clear_host_descriptor ? 32'd0 : stored_host_base[63:32]);
    assign cmd_host_span = descriptor_write[WRITE_SPAN] ? descriptor_data :
                           (clear_host_descriptor ? 32'd0 : stored_host_span);
    assign cmd_length = descriptor_write[WRITE_LENGTH] ? descriptor_data : stored_length;
    assign target = descriptor_write[WRITE_TARGET] ? descriptor_data : stored_target;

    always_ff @(posedge clk) descriptor_data <= bar_writedata;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            descriptor_write <= 0;
            clear_host_descriptor <= 0;
            stored_host_base <= 0;
            stored_host_span <= 0;
            stored_length <= 0;
            stored_target <= 0;
        end else begin
            descriptor_write <= 0;
            if (state == IDLE && bar_write) begin
                descriptor_write[WRITE_HOST_LO] <= bar_address == HOST_LO;
                descriptor_write[WRITE_HOST_HI] <= bar_address == HOST_HI;
                descriptor_write[WRITE_SPAN] <= bar_address == SPAN;
                descriptor_write[WRITE_LENGTH] <= bar_address == LENGTH;
                descriptor_write[WRITE_TARGET] <= bar_address == TARGET;
            end
            clear_host_descriptor <= state == COMPLETE && host_ack;
            if (clear_host_descriptor) begin
                stored_host_base <= 0;
                stored_host_span <= 0;
            end else begin
                if (descriptor_write[WRITE_HOST_LO]) stored_host_base[31:0] <= descriptor_data;
                if (descriptor_write[WRITE_HOST_HI]) stored_host_base[63:32] <= descriptor_data;
                if (descriptor_write[WRITE_SPAN]) stored_host_span <= descriptor_data;
            end
            if (descriptor_write[WRITE_LENGTH]) stored_length <= descriptor_data;
            if (descriptor_write[WRITE_TARGET]) stored_target <= descriptor_data;
        end
    end
""")
    source = replace(source, """            cmd_host_base <= 0;
            cmd_host_span <= 0;
            cmd_length <= 0;
            target <= 0;
""", "")
    source = replace(source, """                        HOST_LO: cmd_host_base[31:0] <= bar_writedata;
                        HOST_HI: cmd_host_base[63:32] <= bar_writedata;
                        SPAN: cmd_host_span <= bar_writedata;
                        LENGTH: cmd_length <= bar_writedata;
                        TARGET: target <= bar_writedata;
""", "")
    return replace(source, """                COMPLETE: if (bar_write && bar_address == ACK && bar_writedata == 1) begin
                    state <= IDLE;
                    final_status <= 0;
                    cmd_host_base <= 0;
                    cmd_host_span <= 0;
""", """                COMPLETE: if (host_ack) begin
                    state <= IDLE;
                    final_status <= 0;
""").encode()


def checked_sources(original, receipt=PROOF):
    revised = candidate(original)
    evidence = json.loads(receipt.read_bytes())
    bench = HERE / "h2c_bar_descriptor_tb.sv"
    driver = HERE / "test_h2c_bar_descriptor.py"
    if (evidence["base_id"], evidence["control_sha256"], evidence["candidate_sha256"],
        evidence["testbench_sha256"], evidence["driver_sha256"], evidence["physical_hardware"],
        evidence["clock_by_clock_exact"]) != (PARENT, CONTROL_SHA, digest(revised),
        digest(bench.read_bytes()), digest(driver.read_bytes()), False, True):
        raise ValueError("the H2C BAR candidate differs from the directed evidence")
    return {SOURCE: revised}
