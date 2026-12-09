#!/usr/bin/env python3
"""Keep Bank A calibration away from command FIFO pop with local spill storage."""

import json

from stage import replace
from stage_c2h_ar import HERE, digest
from stage_c8_h2c_completion_reject import BASE


EMIF = "prepared/emif/hawkeye_codec_emif.sv"
BUFFER = "prepared/emif/hawkeye_pr_read_buffer.sv"
CONTROL = {EMIF: "7bc4c3fd4cb469a85f80ff37e043b3d7b83cfa33d19dd45729786ebc3c32dcbe",
           BUFFER: "8254beba684028ad62ab825259eb3ceafcc67e101610a6fe470d14a43523d659"}
PROOF = HERE / "c8-bank-a-calibration-admission-directed.json"


def candidate(sources):
    if any(digest(sources[name]) != value for name, value in CONTROL.items()):
        raise ValueError("expected the exact b5f7 Bank A wrapper and native command FIFO")
    source = sources[EMIF].decode()
    anchor = "    wire a_native_calibrated = a_native_reset_n && a_cal_success && !a_cal_failed;\n"
    source = replace(source, anchor, anchor + """    wire a_command_space, a_launch_spill;
    assign a_command_ready = a_command_space && !a_launch_spill;
""")
    source = replace(source, "        .input_valid(a_command_read || a_command_write), .input_ready(a_command_ready),",
                     "        .input_valid((a_command_read || a_command_write) && !a_launch_spill),\n"
                     "        .input_ready(a_command_space),")
    source = replace(source, "        .empty(a_launch_empty)\n", "        .empty(a_launch_empty), .spill_occupied(a_launch_spill)\n")
    return replace(source, """    output logic [WIDTH-1:0] hmc_payload,
    output logic empty
);
    logic read_pending, write_pending;

    assign empty = !read_pending && !write_pending;
    // Calibration loss suspends both ownership changes and HMC commands.
    // A waiting command resumes with the same payload after calibration.
    assign command_ready = reset_n && calibrated && (empty || hmc_ready);
    assign hmc_read = calibrated && read_pending;
    assign hmc_write = calibrated && write_pending;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            read_pending <= 1'b0;
            write_pending <= 1'b0;
        end else if (command_ready) begin
            read_pending <= command_valid && !command_write;
            write_pending <= command_valid && command_write;
        end
    end

    // Sampling while free keeps publication out of the payload write enable.
    // A retiring command can be replaced on the same edge.
    always_ff @(posedge clk) begin
        if (command_ready)
            hmc_payload <= command_payload;
    end""", """    output logic [WIDTH-1:0] hmc_payload,
    output logic empty,
    output logic spill_occupied
);
    logic read_pending, write_pending, spill_write;
    logic [WIDTH-1:0] spill_payload;
    (* preserve, dont_retime *) logic calibrated_for_admission;
    wire launch_empty = !read_pending && !write_pending;
    wire advance_launch = launch_empty || (calibrated && hmc_ready);
    wire accept_command = command_valid && command_ready;

    assign empty = launch_empty && !spill_occupied;
    assign command_ready = reset_n && calibrated_for_admission && !spill_occupied && (launch_empty || hmc_ready);
    assign hmc_read = calibrated && read_pending;
    assign hmc_write = calibrated && write_pending;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            calibrated_for_admission <= 1'b0;
            read_pending <= 1'b0;
            write_pending <= 1'b0;
            spill_occupied <= 1'b0;
        end else begin
            calibrated_for_admission <= calibrated;
            if (advance_launch) begin
                read_pending <= spill_occupied ? !spill_write : accept_command && !command_write;
                write_pending <= spill_occupied ? spill_write : accept_command && command_write;
                spill_occupied <= 1'b0;
            end else if (accept_command) begin
                // A just-lost calibration can prevent retirement after the
                // local FIFO already offered a replacement. Keep both owners.
                spill_occupied <= 1'b1;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (advance_launch && spill_occupied)
            hmc_payload <= spill_payload;
        else if (advance_launch && accept_command)
            hmc_payload <= command_payload;
        if (!advance_launch && accept_command)
            {spill_write, spill_payload} <= {command_write, command_payload};
    end""").encode()


def checked_sources(sources, receipt=PROOF):
    revised = candidate(sources)
    proof = json.loads(receipt.read_bytes())
    if (proof["parent_base_id"], proof["control_sha256"], proof["candidate_sha256"],
        proof["physical_hardware"], proof["warm_launch_streak"], proof["maximum_owned_commands"],
        proof["overflow_calibration_losses_exercised"]) != (BASE, CONTROL, digest(revised), False, 96, 3, 2):
        raise ValueError("Bank A calibration source differs from its ordered fault and stall regression")
    return {EMIF: revised}
