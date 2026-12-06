`timescale 1ns/1ps
// Two host descriptors for one ordered codec stream. Packet slots remain
// owned until host retirement. A codec launch is acceptance of an AU by the
// codec ingress adapter, while codec_done means its AV1 packet is committed.
module codec_descriptor_queue #(
    parameter int MAX_PACKET_BYTES = 196608,
    parameter int MAX_INPUT_PACKET_BYTES = MAX_PACKET_BYTES
) (
    input logic clk, reset,
    input logic reset_request, adapters_idle,
    output logic quiesce, reset_ack,

    input logic submit_valid,
    output logic submit_ready,
    input logic [31:0] submit_tag, submit_bytes, submit_capacity,
    input logic [63:0] submit_pts, submit_source, submit_destination,

    output logic input_valid, input_slot,
    input logic input_ready,
    output logic [63:0] input_source,
    output logic [31:0] input_bytes,
    input logic input_done, input_done_slot,
    output logic input_done_ready,
    input logic [7:0] input_status,

    output logic codec_valid, codec_slot,
    input logic codec_ready,
    output logic [31:0] codec_bytes, codec_tag,
    output logic [63:0] codec_pts,
    input logic codec_done, codec_done_slot,
    output logic codec_done_ready,
    input logic [7:0] codec_status,
    input logic [31:0] codec_result_bytes,
    input logic codec_result_key,

    output logic output_valid, output_slot,
    input logic output_ready,
    output logic [63:0] output_destination,
    output logic [31:0] output_bytes,
    input logic output_done, output_done_slot,
    output logic output_done_ready,
    input logic [7:0] output_status,

    output logic result_valid, result_slot,
    input logic result_ready,
    output logic [31:0] result_tag, result_bytes,
    output logic [63:0] result_pts,
    output logic result_key,
    output logic [7:0] result_status
);
    localparam logic [7:0] INVALID_LENGTH = 8'h01;
    typedef enum logic [2:0] {
        EMPTY, QUEUED, INPUT_ACTIVE, CODEC_READY, CODEC_ACTIVE, OUTPUT_READY, OUTPUT_ACTIVE, DONE
    } slot_state_t;
    typedef enum logic [1:0] {RUN, DRAIN, ACK} reset_state_t;
    typedef struct packed {
        logic [31:0] tag, bytes;
        logic [63:0] pts, source, destination;
    } descriptor_t;
    typedef struct packed {
        logic [31:0] bytes;
        logic key;
        logic [7:0] status;
    } result_t;

    slot_state_t slot_state [2];
    descriptor_t descriptor [2];
    // Keep capacity in separate registers for the dynamically selected length check.
    logic [31:0] descriptor_capacity [2];
    result_t completion [2];
    reset_state_t reset_state;
    logic head, tail;
    wire other = !head;
    wire input_active = slot_state[0] == INPUT_ACTIVE || slot_state[1] == INPUT_ACTIVE;
    wire output_active = slot_state[0] == OUTPUT_ACTIVE || slot_state[1] == OUTPUT_ACTIVE;
    wire expected_codec_completion = slot_state[head] == CODEC_ACTIVE ? head : other;
    wire valid_submit_lengths = submit_bytes != 0 && submit_bytes <= MAX_INPUT_PACKET_BYTES &&
                                submit_capacity != 0 && submit_capacity <= MAX_PACKET_BYTES;
    wire valid_result_length = codec_result_bytes != 0 &&
                               codec_result_bytes <= descriptor_capacity[codec_done_slot];

    // All stage command ports share the quiesce cancellation boundary.
    // Before reporting adapters_idle, adapters drain accepted operations,
    // including AXI responses and posted-write fences, and discard old offers.
    assign quiesce = reset || reset_request || reset_state != RUN;
    assign reset_ack = !reset && reset_state == ACK;
    assign submit_ready = !quiesce && slot_state[tail] == EMPTY;

    assign input_slot = slot_state[head] == QUEUED ? head : other;
    assign input_valid = !quiesce && !input_active && slot_state[input_slot] == QUEUED;
    assign input_source = descriptor[input_slot].source;
    assign input_bytes = descriptor[input_slot].bytes;
    assign input_done_ready = !reset && (quiesce || slot_state[input_done_slot] == INPUT_ACTIVE);

    assign codec_slot = slot_state[head] == CODEC_READY ? head : other;
    assign codec_valid = !quiesce && slot_state[codec_slot] == CODEC_READY;
    assign codec_bytes = descriptor[codec_slot].bytes;
    assign codec_pts = descriptor[codec_slot].pts;
    assign codec_tag = descriptor[codec_slot].tag;
    assign codec_done_ready = !reset && (quiesce || (
        codec_done_slot == expected_codec_completion && slot_state[codec_done_slot] == CODEC_ACTIVE));

    assign output_slot = slot_state[head] == OUTPUT_READY ? head : other;
    assign output_valid = !quiesce && !output_active && slot_state[output_slot] == OUTPUT_READY;
    assign output_destination = descriptor[output_slot].destination;
    assign output_bytes = completion[output_slot].bytes;
    assign output_done_ready = !reset && (quiesce || slot_state[output_done_slot] == OUTPUT_ACTIVE);

    assign result_valid = !quiesce && slot_state[head] == DONE;
    assign result_slot = head;
    assign result_tag = descriptor[head].tag;
    assign result_pts = descriptor[head].pts;
    assign result_bytes = completion[head].bytes;
    assign result_key = completion[head].key;
    assign result_status = completion[head].status;

    always_ff @(posedge clk) begin
        if (reset) begin
            reset_state <= RUN;
            head <= 0;
            tail <= 0;
            slot_state[0] <= EMPTY;
            slot_state[1] <= EMPTY;
        end else if (quiesce) begin
            case (reset_state)
                RUN: reset_state <= DRAIN;
                DRAIN: if (adapters_idle) begin
                    head <= 0;
                    tail <= 0;
                    slot_state[0] <= EMPTY;
                    slot_state[1] <= EMPTY;
                    reset_state <= ACK;
                end
                ACK: if (!reset_request) reset_state <= RUN;
                default: reset_state <= DRAIN;
            endcase
        end else begin
            if (submit_valid && submit_ready) begin
                descriptor[tail] <= {submit_tag,submit_bytes,submit_pts,submit_source,submit_destination};
                descriptor_capacity[tail] <= submit_capacity;
                completion[tail] <= {32'd0,1'b0,valid_submit_lengths ? 8'd0 : INVALID_LENGTH};
                slot_state[tail] <= valid_submit_lengths ? QUEUED : DONE;
                tail <= !tail;
            end
            if (input_valid && input_ready) slot_state[input_slot] <= INPUT_ACTIVE;
            if (input_done && input_done_ready) begin
                slot_state[input_done_slot] <= input_status == 0 ? CODEC_READY : DONE;
                completion[input_done_slot].status <= input_status;
            end
            if (codec_valid && codec_ready) slot_state[codec_slot] <= CODEC_ACTIVE;
            if (codec_done && codec_done_ready) begin
                if (codec_status == 0 && valid_result_length) begin
                    slot_state[codec_done_slot] <= OUTPUT_READY;
                    completion[codec_done_slot] <= {codec_result_bytes,codec_result_key,8'd0};
                end else begin
                    slot_state[codec_done_slot] <= DONE;
                    completion[codec_done_slot] <= {32'd0,1'b0,codec_status != 0 ? codec_status : INVALID_LENGTH};
                end
            end
            if (output_valid && output_ready) slot_state[output_slot] <= OUTPUT_ACTIVE;
            if (output_done && output_done_ready) begin
                slot_state[output_done_slot] <= DONE;
                if (output_status != 0) completion[output_done_slot] <= {32'd0,1'b0,output_status};
            end
            if (result_valid && result_ready) begin
                slot_state[head] <= EMPTY;
                head <= !head;
            end
        end
    end
endmodule
