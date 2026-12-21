// The pinned 1080p I_PCM all-IDR framing, with four raster samples per beat.
// Headers already contain Annex B escaping. Payload bytes are escaped in
// the verified word packer, with zero history retained across every beat.
module avc_intra_pcm1080_pack4 (
    input logic clk, reset,
    input logic start_valid, commit_picture,
    output logic start_ready,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [31:0] pixels,
    output logic byte_valid,
    input logic byte_ready,
    output logic [31:0] byte_data,
    output logic [2:0] byte_count,
    output logic byte_last
);
    `include "avc_intra_pcm_headers.svh"

    localparam int HeaderIndexBits = $clog2(HeaderBytes);
    localparam int MacroblockBits = $clog2(120 * 68);
    typedef enum logic [2:0] {IDLE, HEADER, PCM, NEXT_MB, TRAILER} state_t;
    state_t state;
    logic idr_id, empty, raw_valid, raw_ready;
    logic [HeaderIndexBits-1:0] header_index;
    logic [MacroblockBits-1:0] macroblock;
    logic [6:0] sample_word;
    logic [31:0] raw_data;
    logic [2:0] raw_count;

    assign start_ready = !reset && state == IDLE && empty;
    assign pixel_ready = !reset && state == PCM && raw_ready;
    assign raw_valid = !reset && state != IDLE && (state != PCM || pixel_valid);

    always_comb begin
        raw_data = 0;
        raw_count = 1;
        case (state)
            HEADER: raw_data = {24'd0, idr_id ? Header1[header_index] : Header0[header_index]};
            PCM: begin
                raw_data = pixels;
                raw_count = 4;
            end
            NEXT_MB: begin
                raw_data = 32'h0000000d;
                raw_count = 2;
            end
            TRAILER: raw_data = 32'h00000080;
            default: ;
        endcase
    end

    avc_escape_pack4 pack (
        .clk, .reset, .start_picture(start_valid && start_ready), .flush_partial(1'b0),
        .raw_valid, .raw_ready, .raw_data, .raw_count, .raw_escape(state != HEADER), .raw_last(state == TRAILER),
        .out_valid(byte_valid), .out_ready(byte_ready), .out_data(byte_data),
        .out_count(byte_count), .out_last(byte_last), .empty
    );

    // A rejected or canceled packet must not consume a published IDR ID.
    always_ff @(posedge clk) begin
        if (reset) idr_id <= 0;
        else if (commit_picture) idr_id <= !idr_id;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
        end else if (start_valid && start_ready) begin
            state <= HEADER;
            header_index <= 0;
            macroblock <= 0;
            sample_word <= 0;
        end else if (raw_valid && raw_ready) begin
            case (state)
                HEADER: begin
                    if (header_index == HeaderIndexBits'(HeaderBytes-1)) state <= PCM;
                    else header_index <= header_index + 1'b1;
                end
                PCM: begin
                    if (sample_word == 95) begin
                        sample_word <= 0;
                        if (macroblock == MacroblockBits'(120*68-1)) state <= TRAILER;
                        else begin
                            macroblock <= macroblock + 1'b1;
                            state <= NEXT_MB;
                        end
                    end else sample_word <= sample_word + 1'b1;
                end
                NEXT_MB: state <= PCM;
                TRAILER: state <= IDLE;
                default: ;
            endcase
        end
    end
endmodule
