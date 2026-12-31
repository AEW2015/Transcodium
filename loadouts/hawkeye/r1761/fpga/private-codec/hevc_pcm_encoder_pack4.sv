// Pinned 1080p Main all-IDR I_PCM framing with four samples per beat.
// The pre-escaped header's final byte is nonzero in the verified ROM,
// establishing zero history before the first CABAC prefix.
module p4v2_hevc_pcm_encoder_pack4 #(
    parameter int HEADER_BYTES = 98,
    parameter string HEADER_FILE = "pcm-rtl/header.hex",
    parameter string PREFIX_FILE = "pcm-rtl/prefixes.hex"
) (
    input logic clk, reset,
    input logic start_valid,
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
    localparam int HeaderIndexWidth = HEADER_BYTES > 1 ? $clog2(HEADER_BYTES) : 1;
    typedef enum logic [2:0] {IDLE, HEADER, PREFIX, SAMPLES, END_PACKET} state_t;
    state_t state;
    logic [7:0] header [HEADER_BYTES];
    logic [15:0] prefixes [64];
    logic [HeaderIndexWidth-1:0] header_index;
    logic [5:0] prefix_index;
    logic [12:0] ctu_index;
    logic [6:0] sample_word;
    logic [31:0] raw_data;
    logic [2:0] raw_count;
    logic raw_valid, raw_ready, empty;

    initial begin
        $readmemh(HEADER_FILE, header);
        $readmemh(PREFIX_FILE, prefixes);
    end

    assign start_ready = !reset && state == IDLE && empty;
    assign pixel_ready = !reset && state == SAMPLES && raw_ready;
    assign raw_valid = !reset && state != IDLE && (state != SAMPLES || pixel_valid);
    always_comb begin
        raw_data = 0;
        raw_count = 1;
        case (state)
            HEADER: raw_data = {24'd0, header[header_index]};
            PREFIX: begin
                raw_data = {16'd0, prefixes[prefix_index][7:0], prefixes[prefix_index][15:8]};
                raw_count = 2;
            end
            SAMPLES: begin
                raw_data = pixels;
                raw_count = 4;
            end
            END_PACKET: begin
                raw_data = 32'h000040fe;
                raw_count = 2;
            end
            default: ;
        endcase
    end

    p4v2_avc_escape_pack4 pack (
        .clk, .reset, .start_picture(start_valid && start_ready), .flush_partial(1'b0),
        .raw_valid, .raw_ready, .raw_data, .raw_count, .raw_escape(state != HEADER), .raw_last(state == END_PACKET),
        .out_valid(byte_valid), .out_ready(byte_ready), .out_data(byte_data),
        .out_count(byte_count), .out_last(byte_last), .empty
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
        end else if (start_valid && start_ready) begin
            state <= HEADER;
            header_index <= 0;
            prefix_index <= 0;
            ctu_index <= 0;
            sample_word <= 0;
        end else if (raw_valid && raw_ready) begin
            case (state)
                HEADER: begin
                    if (header_index == HeaderIndexWidth'(HEADER_BYTES-1)) state <= PREFIX;
                    else header_index <= header_index + 1'b1;
                end
                PREFIX: state <= SAMPLES;
                SAMPLES: begin
                    if (sample_word != 95) sample_word <= sample_word + 1'b1;
                    else if (ctu_index == 8159) state <= END_PACKET;
                    else begin
                        sample_word <= 0;
                        ctu_index <= ctu_index + 1'b1;
                        if (!(&prefix_index)) prefix_index <= prefix_index + 1'b1;
                        state <= PREFIX;
                    end
                end
                END_PACKET: state <= IDLE;
                default: ;
            endcase
        end
    end
endmodule
