`timescale 1ns/1ps
// A descriptor ring for one ordered codec stream. Packet slots remain
// owned until host retirement. A codec launch is acceptance of an AU by the
// codec ingress adapter, while codec_done means its AV1 packet is committed.
module codec_descriptor_queue #(
    parameter int MAX_PACKET_BYTES = 196608,
    parameter int MAX_INPUT_PACKET_BYTES = MAX_PACKET_BYTES,
    parameter int DEPTH = 2,
    localparam int SLOT_BITS = $clog2(DEPTH)
) (
    input logic clk, reset,
    input logic reset_request, adapters_idle,
    output logic quiesce, reset_ack,

    input logic submit_valid,
    output logic submit_ready,
    input logic [31:0] submit_tag, submit_bytes, submit_capacity,
    input logic [63:0] submit_pts, submit_source, submit_destination,

    output logic input_valid,
    output logic [SLOT_BITS-1:0] input_slot,
    input logic input_ready,
    output logic [63:0] input_source,
    output logic [31:0] input_bytes,
    input logic input_done,
    input logic [SLOT_BITS-1:0] input_done_slot,
    output logic input_done_ready,
    input logic [7:0] input_status,

    output logic codec_valid,
    output logic [SLOT_BITS-1:0] codec_slot,
    input logic codec_ready,
    output logic [31:0] codec_bytes, codec_tag,
    output logic [63:0] codec_pts,
    input logic codec_done,
    input logic [SLOT_BITS-1:0] codec_done_slot,
    output logic codec_done_ready,
    input logic [7:0] codec_status,
    input logic [31:0] codec_result_bytes,
    input logic codec_result_key,

    output logic output_valid,
    output logic [SLOT_BITS-1:0] output_slot,
    input logic output_ready,
    output logic [63:0] output_destination,
    output logic [31:0] output_bytes,
    input logic output_done,
    input logic [SLOT_BITS-1:0] output_done_slot,
    output logic output_done_ready,
    input logic [7:0] output_status,

    output logic result_valid,
    output logic [SLOT_BITS-1:0] result_slot,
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

    // Fill the index range for array reads, including the unused index in
    // the three-slot configuration. Only DEPTH entries participate in the ring.
    localparam int STORAGE_SLOTS = 1 << SLOT_BITS;
    slot_state_t slot_state [STORAGE_SLOTS];
    descriptor_t descriptor [STORAGE_SLOTS];
    // Keep capacity in separate registers for the dynamically selected length check.
    logic [31:0] descriptor_capacity [STORAGE_SLOTS];
    result_t completion [STORAGE_SLOTS];
    reset_state_t reset_state;
    typedef logic [SLOT_BITS-1:0] slot_t;
    slot_t head, tail;
    logic input_active, output_active;
    logic [SLOT_BITS:0] codec_active_count;
    slot_t expected_codec_completion;

    function automatic slot_t next_slot(input slot_t slot);
        return slot == slot_t'(DEPTH-1) ? '0 : slot + 1'b1;
    endfunction

    function automatic slot_t oldest_with_state(input slot_state_t wanted);
        slot_t selected, candidate;
        logic found;
        selected = head;
        candidate = head;
        found = 0;
        for (int offset = 0; offset < DEPTH; offset++) begin
            if (!found && slot_state[candidate] == wanted) begin
                selected = candidate;
                found = 1;
            end
            candidate = next_slot(candidate);
        end
        return selected;
    endfunction

    always_comb begin
        expected_codec_completion = oldest_with_state(CODEC_ACTIVE);
        input_slot = oldest_with_state(QUEUED);
        codec_slot = oldest_with_state(CODEC_READY);
        output_slot = oldest_with_state(OUTPUT_READY);
        input_active = 0;
        output_active = 0;
        codec_active_count = 0;
        for (int slot = 0; slot < DEPTH; slot++) begin
            input_active |= slot_state[slot] == INPUT_ACTIVE;
            output_active |= slot_state[slot] == OUTPUT_ACTIVE;
            codec_active_count += (SLOT_BITS+1)'(slot_state[slot] == CODEC_ACTIVE);
        end
    end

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

    assign input_valid = !quiesce && !input_active && slot_state[input_slot] == QUEUED;
    assign input_source = descriptor[input_slot].source;
    assign input_bytes = descriptor[input_slot].bytes;
    assign input_done_ready = !reset && (quiesce ||
        (int'(input_done_slot) < DEPTH && slot_state[input_done_slot] == INPUT_ACTIVE));

    assign codec_valid = !quiesce && codec_active_count < 2 && slot_state[codec_slot] == CODEC_READY;
    assign codec_bytes = descriptor[codec_slot].bytes;
    assign codec_pts = descriptor[codec_slot].pts;
    assign codec_tag = descriptor[codec_slot].tag;
    assign codec_done_ready = !reset && (quiesce || (
        codec_done_slot == expected_codec_completion && slot_state[codec_done_slot] == CODEC_ACTIVE));

    assign output_valid = !quiesce && !output_active && slot_state[output_slot] == OUTPUT_READY;
    assign output_destination = descriptor[output_slot].destination;
    assign output_bytes = completion[output_slot].bytes;
    assign output_done_ready = !reset && (quiesce ||
        (int'(output_done_slot) < DEPTH && slot_state[output_done_slot] == OUTPUT_ACTIVE));

    assign result_valid = !quiesce && slot_state[head] == DONE;
    assign result_slot = head;
    assign result_tag = descriptor[head].tag;
    assign result_pts = descriptor[head].pts;
    assign result_bytes = completion[head].bytes;
    assign result_key = completion[head].key;
    assign result_status = completion[head].status;

    for (genvar slot = 0; slot < STORAGE_SLOTS; slot++) begin : descriptor_storage
        if (slot < DEPTH) begin : admitted
            always_ff @(posedge clk) begin
                if (submit_valid && submit_ready && tail == slot_t'(slot)) begin
                    descriptor[slot] <= {submit_tag, submit_bytes, submit_pts, submit_source, submit_destination};
                    descriptor_capacity[slot] <= submit_capacity;
                end
            end
        end else begin : unused
            assign descriptor[slot] = '0;
            assign descriptor_capacity[slot] = '0;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            reset_state <= RUN;
            head <= 0;
            tail <= 0;
            for (int slot = 0; slot < DEPTH; slot++) slot_state[slot] <= EMPTY;
        end else if (quiesce) begin
            case (reset_state)
                RUN: reset_state <= DRAIN;
                DRAIN: if (adapters_idle) begin
                    head <= 0;
                    tail <= 0;
                    for (int slot = 0; slot < DEPTH; slot++) slot_state[slot] <= EMPTY;
                    reset_state <= ACK;
                end
                ACK: if (!reset_request) reset_state <= RUN;
                default: reset_state <= DRAIN;
            endcase
        end else begin
            if (submit_valid && submit_ready) begin
                completion[tail] <= {32'd0,1'b0,valid_submit_lengths ? 8'd0 : INVALID_LENGTH};
                slot_state[tail] <= valid_submit_lengths ? QUEUED : DONE;
                tail <= next_slot(tail);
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
                head <= next_slot(head);
            end
        end
    end
endmodule
