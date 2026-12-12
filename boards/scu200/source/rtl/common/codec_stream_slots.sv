`timescale 1ns/1ps
// Associate the codec's ordered, untagged output with two accepted input
// descriptors. A slot remains owned through the result store's commit.
module codec_stream_slots #(
    parameter int MAX_PACKET_BYTES = 196608,
    parameter int MAX_INPUT_PACKET_BYTES = MAX_PACKET_BYTES,
    parameter int SOURCE_WIDTH = 8,
    parameter int RESULT_WIDTH = 8
) (
    input logic clk, reset, quiesce, storage_idle,
    output logic association_idle, protocol_error,

    input logic codec_valid, codec_slot,
    output logic codec_ready,
    input logic [31:0] codec_tag, codec_bytes,
    input logic [63:0] codec_pts,
    output logic codec_done, codec_done_slot,
    input logic codec_done_ready,
    output logic [7:0] codec_status,
    output logic [31:0] codec_result_bytes,
    output logic codec_result_key,

    output logic source_open_valid, source_open_slot,
    input logic source_open_ready,
    output logic [31:0] source_open_bytes,
    input logic source_valid, source_slot, source_last,
    output logic source_ready,
    input logic [SOURCE_WIDTH-1:0] source_data,

    output logic hevc_valid, hevc_last,
    input logic hevc_ready,
    output logic [SOURCE_WIDTH-1:0] hevc_data,
    input logic av1_valid, av1_last, av1_key,
    output logic av1_ready,
    input logic [RESULT_WIDTH-1:0] av1_data,

    output logic result_open_valid, result_open_slot,
    input logic result_open_ready,
    output logic [31:0] result_open_tag,
    output logic [63:0] result_open_pts,
    output logic result_valid, result_slot, result_last,
    input logic result_ready,
    output logic [RESULT_WIDTH-1:0] result_data,
    input logic result_commit_valid, result_commit_slot,
    output logic result_commit_ready,
    input logic [7:0] result_commit_status
);
    typedef enum logic [1:0] {SOURCE_IDLE, SOURCE_OPEN, SOURCE_DATA} source_state_t;
    typedef enum logic [1:0] {RESULT_IDLE, RESULT_DATA, RESULT_COMMIT, RESULT_COMPLETE} result_state_t;
    typedef struct packed {
        logic slot;
        logic [31:0] tag;
        logic [63:0] pts;
    } association_t;

    source_state_t source_state;
    result_state_t result_state;
    association_t ownership [2];
    logic [1:0] owned, input_closed;
    logic head, tail, feeding;
    localparam int REMAINING_WIDTH = $clog2(MAX_INPUT_PACKET_BYTES+1);
    logic [REMAINING_WIDTH-1:0] remaining;
    logic [31:0] bytes_written;
    logic [7:0] commit_status;
    logic key;
    wire active = !reset && !quiesce && !protocol_error;
    wire duplicate = (owned[0] && ownership[0].slot == codec_slot) ||
                     (owned[1] && ownership[1].slot == codec_slot);
    wire accept = codec_valid && codec_ready;
    wire complete = codec_done && codec_done_ready;
    localparam int SOURCE_BYTES = SOURCE_WIDTH == 288 ? 32 : 1;
    logic source_last_beat, valid_keep;
    if (SOURCE_WIDTH == 288) begin : beat_ingress
        logic [31:0] tail_keep;
        logic last_beat;
        assign source_last_beat = last_beat;
        assign valid_keep = source_data[287:256] == (last_beat ? tail_keep : '1);
        always_ff @(posedge clk) begin
            if (accept) begin
                last_beat <= (codec_bytes <= 32);
                tail_keep <= codec_bytes[4:0] == 0 ? '1 : (32'd1 << codec_bytes[4:0]) - 1'b1;
            end else if (hevc_valid && hevc_ready && !last_beat) last_beat <= (remaining <= 64);
        end
    end else begin : byte_ingress
        assign source_last_beat = remaining == 1;
        assign valid_keep = 1;
    end
    wire valid_source = source_slot == ownership[feeding].slot &&
                        source_last == source_last_beat && valid_keep;
    logic [31:0] beat_bytes;
    if (RESULT_WIDTH == 17) begin : pair_result
        assign beat_bytes = av1_data[16] ? 32'd2 : 32'd1;
    end else if (RESULT_WIDTH == 68) begin : wide_result
        assign beat_bytes = 32'(av1_data[67:64]);
    end else begin : byte_result
        assign beat_bytes = 32'd1;
    end
    wire within_limit = beat_bytes != 0 && beat_bytes <= 8 &&
                        bytes_written <= MAX_PACKET_BYTES - beat_bytes;

    assign association_idle = owned == 0 && source_state == SOURCE_IDLE && result_state == RESULT_IDLE;
    assign codec_ready = active && source_state == SOURCE_IDLE && !owned[tail] && !duplicate &&
                         codec_bytes != 0 && codec_bytes <= MAX_INPUT_PACKET_BYTES;
    assign source_open_valid = active && source_state == SOURCE_OPEN;
    assign source_open_slot = ownership[feeding].slot;
    assign source_open_bytes = 32'(remaining);
    assign hevc_valid = active && source_state == SOURCE_DATA && source_valid && valid_source;
    assign source_ready = active && source_state == SOURCE_DATA && valid_source && hevc_ready;
    assign hevc_data = source_data;
    assign hevc_last = source_last_beat;

    assign result_open_valid = active && result_state == RESULT_IDLE && owned[head] && av1_valid;
    assign result_open_slot = ownership[head].slot;
    assign result_open_tag = ownership[head].tag;
    assign result_open_pts = ownership[head].pts;
    assign result_valid = active && result_state == RESULT_DATA && within_limit && av1_valid;
    assign av1_ready = active && result_state == RESULT_DATA && within_limit && result_ready;
    assign result_slot = ownership[head].slot;
    assign result_data = av1_data;
    assign result_last = av1_last;
    assign result_commit_ready = !reset && (quiesce ||
        (active && result_state == RESULT_COMMIT && result_commit_slot == ownership[head].slot));

    assign codec_done = active && result_state == RESULT_COMPLETE && input_closed[head];
    assign codec_done_slot = ownership[head].slot;
    assign codec_status = commit_status;
    assign codec_result_bytes = bytes_written;
    assign codec_result_key = key;

    always_ff @(posedge clk) begin
        // Storage and stream adapters drain or cancel their ownership before
        // allowing the association FIFO to be reset. No transfer survives
        // quiesce into a later epoch, including partially forwarded AUs.
        if (reset || (quiesce && storage_idle)) begin
            source_state <= SOURCE_IDLE;
            result_state <= RESULT_IDLE;
            owned <= 0;
            input_closed <= 0;
            head <= 0;
            tail <= 0;
            protocol_error <= 0;
        end else if (active) begin
            if (accept) begin
                ownership[tail] <= {codec_slot,codec_tag,codec_pts};
                owned[tail] <= 1;
                input_closed[tail] <= 0;
                tail <= !tail;
                feeding <= tail;
                remaining <= REMAINING_WIDTH'(codec_bytes);
                source_state <= SOURCE_OPEN;
            end
            if (source_open_valid && source_open_ready) source_state <= SOURCE_DATA;
            if (source_state == SOURCE_DATA && source_valid && !valid_source)
                protocol_error <= 1;
            if (hevc_valid && hevc_ready) begin
                remaining <= hevc_last ? '0 : remaining - REMAINING_WIDTH'(SOURCE_BYTES);
                if (hevc_last) begin
                    source_state <= SOURCE_IDLE;
                    input_closed[feeding] <= 1;
                end
            end

            if (result_open_valid && result_open_ready) begin
                result_state <= RESULT_DATA;
                bytes_written <= 0;
            end
            if (result_state == RESULT_DATA && av1_valid && !within_limit)
                protocol_error <= 1;
            if (result_valid && result_ready) begin
                bytes_written <= bytes_written + beat_bytes;
                if (bytes_written == 0) key <= av1_key;
                if (result_last) result_state <= RESULT_COMMIT;
            end
            if (result_commit_valid && result_commit_ready) begin
                commit_status <= result_commit_status;
                result_state <= RESULT_COMPLETE;
            end
            if (complete) begin
                owned[head] <= 0;
                head <= !head;
                result_state <= RESULT_IDLE;
            end
        end
    end
endmodule
