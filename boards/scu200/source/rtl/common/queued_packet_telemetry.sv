`timescale 1ns/1ps

// Read-only per-physical-slot observations in the PCIe user clock domain.
// The event registers isolate the completion record from data-path control.
module queued_packet_telemetry #(
    parameter int INPUT_WRITE_BURST_BEATS = 1
) (
    input  logic        clk, reset,
    input  logic [31:0] telemetry_epoch,
    input  logic        telemetry_epoch_advance,
    input  logic [11:0] mmio_address,
    output logic [31:0] telemetry_read_data,

    input logic dispatch, dispatch_slot,
    input logic [31:0] dispatch_input_bytes,
    // Slots and validity in order: ingress begin/end, codec begin/end,
    // output begin/fence, input B, and first codec input byte. Input B is
    // owned by the active ingress slot.
    input logic [7:0] stage_valid, stage_slot,
    input logic rx_rq_accept, rx_rc_beat, rx_rc_terminal, rx_rq_wait, rx_ddr_wait,
    input logic input_aw_fire, input_w_fire, input_b_fire,
    input logic input_aw_wait, input_w_wait, input_b_wait,
    input logic publish, publish_slot,
    input logic [31:0] publish_tag, publish_output_bytes,
    input logic [7:0] publish_status
);
    logic [31:0] tick, sample_tick, count;
    logic [31:0] saved [0:1][0:28];
    logic [31:0] frozen_sequence [0:1];
    logic [31:0] work_words [0:1][4:28];
    logic [7:0] work_marks [0:1];

    logic sampled_dispatch, sampled_dispatch_slot;
    logic [31:0] sampled_input_bytes;
    logic [7:0] sampled_stage_valid, sampled_stage_slot;
    logic sampled_rq, sampled_rc, sampled_terminal;
    logic [9:0] sampled_ingress_counters;
    logic sampled_publish, sampled_publish_slot;
    logic [31:0] sampled_tag, sampled_output_bytes;
    logic [7:0] sampled_status;

    logic ingress_active, ingress_slot, wait_first, wait_terminal;
    logic [31:0] first_wait;
    wire clear_record = reset || telemetry_epoch_advance;
    wire sample_ingress_begin = sampled_stage_valid[0];
    wire sample_ingress_end = sampled_stage_valid[1];
    wire [31:0] next_sequence = count == 32'hffff_ffff ? 32'd1 : count + 1;

    always_ff @(posedge clk) begin
        if (reset) tick <= 0;
        else tick <= tick + 1;

        if (clear_record) begin
            sampled_dispatch <= 0;
            sampled_stage_valid <= 0;
            sampled_publish <= 0;
            sampled_rq <= 0;
            sampled_rc <= 0;
            sampled_terminal <= 0;
            sampled_ingress_counters <= 0;
        end else begin
            sample_tick <= tick;
            sampled_dispatch <= dispatch;
            sampled_dispatch_slot <= dispatch_slot;
            sampled_input_bytes <= dispatch_input_bytes;
            sampled_stage_valid <= stage_valid;
            sampled_stage_slot <= stage_slot;
            sampled_rq <= rx_rq_accept;
            sampled_rc <= rx_rc_beat;
            sampled_terminal <= rx_rc_terminal;
            sampled_ingress_counters <= {
                input_b_wait, input_w_wait, input_aw_wait, input_b_fire, input_w_fire,
                input_aw_fire, rx_ddr_wait, rx_rq_wait, rx_rc_beat, rx_rq_accept
            };
            sampled_publish <= publish;
            sampled_publish_slot <= publish_slot;
            sampled_tag <= publish_tag;
            sampled_output_bytes <= publish_output_bytes;
            sampled_status <= publish_status;
        end
    end

    always_ff @(posedge clk) begin
        if (clear_record) begin
            count <= 0;
            ingress_active <= 0;
            wait_first <= 0;
            wait_terminal <= 0;
        end else begin
            if (sampled_publish) count <= count + 1;
            if (sample_ingress_begin) begin
                ingress_active <= 1;
                ingress_slot <= sampled_stage_slot[0];
                wait_first <= 0;
                wait_terminal <= 0;
            end
            if (sample_ingress_end) begin
                ingress_active <= 0;
                wait_first <= 0;
                wait_terminal <= 0;
            end
            if (ingress_active && !sample_ingress_end) begin
                if (sampled_rq) begin
                    wait_first <= 1;
                    wait_terminal <= 1;
                    first_wait <= 1;
                end else if (wait_first) begin
                    if (sampled_rc) wait_first <= 0;
                    else first_wait <= first_wait + 1;
                end
                if (sampled_terminal) wait_terminal <= 0;
            end
        end
    end

    for (genvar slot = 0; slot < 2; slot++) begin : per_slot
        wire for_ingress = ingress_active && ingress_slot == 1'(slot);
        wire for_dispatch = sampled_dispatch && sampled_dispatch_slot == 1'(slot);
        wire for_publish = sampled_publish && sampled_publish_slot == 1'(slot);

        always_ff @(posedge clk) begin
            if (clear_record) begin
                frozen_sequence[slot] <= 0;
                work_marks[slot] <= 0;
            end else begin
                if (for_dispatch) begin
                    work_marks[slot] <= 0;
                    for (int word_index = 7; word_index < 29; word_index++)
                        work_words[slot][word_index] <= 0;
                    work_words[slot][4] <= sampled_input_bytes;
                    work_words[slot][6] <= sample_tick;
                end else begin
                    for (int stage = 0; stage < 8; stage++) begin
                        if (sampled_stage_valid[stage] &&
                            (stage == 6 ? for_ingress : sampled_stage_slot[stage] == 1'(slot)) &&
                            (!work_marks[slot][stage] || stage == 6)) begin
                            work_marks[slot][stage] <= 1;
                            work_words[slot][stage < 6 ? 7 + stage : 21 + stage] <= sample_tick;
                        end
                    end
                    if (for_ingress) begin
                        if (sampled_ingress_counters[0])
                            work_words[slot][14] <= work_words[slot][14] + 1;
                        // Count through the actual raw first RC cycle.
                        if (wait_first) work_words[slot][15] <= work_words[slot][15] + 1;
                        // The terminal classifier runs one cycle after raw
                        // capture. Exclude its cycle to recover the raw time.
                        if (wait_terminal && !sampled_terminal)
                            work_words[slot][16] <= work_words[slot][16] + 1;
                        if (wait_first && sampled_rc && first_wait > work_words[slot][17])
                            work_words[slot][17] <= first_wait;
                        for (int counter = 1; counter < 10; counter++) begin
                            if (sampled_ingress_counters[counter])
                                work_words[slot][17+counter] <= work_words[slot][17+counter] + 1;
                        end
                    end
                end

                if (for_publish) begin
                    frozen_sequence[slot] <= next_sequence;
                    saved[slot][1] <= telemetry_epoch;
                    saved[slot][2] <= sampled_tag;
                    saved[slot][3] <= {16'd0, work_marks[slot], sampled_status};
                    saved[slot][4] <= work_words[slot][4];
                    saved[slot][5] <= sampled_output_bytes;
                    for (int word_index = 6; word_index < 29; word_index++) begin
                        if (word_index != 13)
                            saved[slot][word_index] <= work_words[slot][word_index];
                    end
                    saved[slot][13] <= sample_tick;
                end
            end
        end
    end

    wire read_slot = mmio_address >= 12'h2c0;
    wire [4:0] read_word = mmio_address[6:2] ^ 5'h10;
    always_comb begin
        telemetry_read_data = 0;
        case (mmio_address)
            12'h200: telemetry_read_data = 32'h54505131;
            12'h204: telemetry_read_data = 1;
            12'h208: telemetry_read_data = count;
            12'h20c: telemetry_read_data = telemetry_epoch;
            12'h210: telemetry_read_data = 250000000;
            12'h214: telemetry_read_data = INPUT_WRITE_BURST_BEATS;
            12'h218: telemetry_read_data = 2;
            12'h21c: telemetry_read_data = 128;
            default: if (mmio_address >= 12'h240 && mmio_address < 12'h340 &&
                         mmio_address[1:0] == 0 && frozen_sequence[read_slot] != 0) begin
                if (read_word == 0)
                    telemetry_read_data = frozen_sequence[read_slot];
                else if (read_word < 29)
                    telemetry_read_data = saved[read_slot][read_word];
            end
        endcase
    end
endmodule
