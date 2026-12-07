// Ordered access-unit decoder for the all-IDR I_PCM diagnostic.
// The consumer writes provisional macroblock-order samples and commits them
// only after a successful terminal status and its own final memory fence.
module avc_intra_pcm_decode1080 #(
    parameter int FRAME_MBS = 120 * 68
) (
    input  logic       clk,
    input  logic       reset,
    input  logic       start_valid,
    output logic       start_ready,
    input  logic       byte_valid,
    output logic       byte_ready,
    input  logic [7:0] byte_data,
    input  logic       byte_last,
    output logic       pixel_valid,
    input  logic       pixel_ready,
    output logic [7:0] pixel_data,
    output logic       done_valid,
    input  logic       done_ready,
    output logic [7:0] done_status
);
    `include "avc_intra_pcm_headers.svh"

    localparam int HeaderIndexBits = $clog2(HeaderBytes);
    localparam int MacroblockBits = FRAME_MBS > 1 ? $clog2(FRAME_MBS) : 1;
    localparam logic [7:0] OK = 8'h00, UNSUPPORTED_HEADER = 8'h20, UNSUPPORTED_MB = 8'h21,
                           BAD_RBSP = 8'h22, TRUNCATED = 8'h23, TRAILING_DATA = 8'h24;
    typedef enum logic [2:0] {IDLE, HEADER, PCM, MB_TYPE, MB_ALIGN, TRAILER, DRAIN, REPORT} state_t;
    state_t state;

    logic [HeaderIndexBits-1:0] header_index;
    logic [MacroblockBits-1:0] macroblock;
    logic [8:0] sample_index;
    logic [1:0] zeros;
    logic can_match0, can_match1, match0, match1;
    logic escape, pending_escape, malformed;
    logic accept;

    assign start_ready = !reset && state == IDLE;
    assign done_valid = !reset && state == REPORT;
    assign byte_ready = !reset && state != IDLE && state != REPORT &&
                        (state != PCM || escape || malformed || pixel_ready);
    assign accept = byte_valid && byte_ready;
    assign escape = zeros == 2 && byte_data == 3;
    assign malformed = (zeros == 2 && byte_data < 3) || (pending_escape && byte_data > 3);
    assign pixel_valid = !reset && state == PCM && byte_valid && !escape && !malformed;
    assign pixel_data = byte_data;
    assign match0 = can_match0 && byte_data == Header0[header_index];
    assign match1 = can_match1 && byte_data == Header1[header_index];

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            done_status <= OK;
            zeros <= '0;
            pending_escape <= 1'b0;
        end else if (done_valid && done_ready) begin
            state <= IDLE;
        end else if (start_valid && start_ready) begin
            state <= HEADER;
            header_index <= '0;
            macroblock <= '0;
            sample_index <= '0;
            zeros <= '0;
            can_match0 <= 1'b1;
            can_match1 <= 1'b1;
            pending_escape <= 1'b0;
            done_status <= OK;
        end else if (accept) begin
            if (byte_data != 0) zeros <= '0;
            else if (zeros != 2) zeros <= zeros + 1'b1;

            if (state == DRAIN) begin
                if (byte_last) state <= REPORT;
            end else if (state == HEADER && !(match0 || match1)) begin
                done_status <= UNSUPPORTED_HEADER;
                state <= byte_last ? REPORT : DRAIN;
            end else if (state != HEADER && malformed) begin
                done_status <= BAD_RBSP;
                state <= byte_last ? REPORT : DRAIN;
            end else if (byte_last && (state != TRAILER || escape)) begin
                done_status <= TRUNCATED;
                state <= REPORT;
            end else if (state != HEADER && escape) begin
                pending_escape <= 1'b1;
            end else begin
                pending_escape <= 1'b0;
                unique case (state)
                    HEADER: begin
                        can_match0 <= match0;
                        can_match1 <= match1;
                        if (header_index == HeaderIndexBits'(HeaderBytes - 1)) state <= PCM;
                        else header_index <= header_index + 1'b1;
                    end
                    PCM: begin
                        if (sample_index == 9'd383) begin
                            sample_index <= '0;
                            if (macroblock == MacroblockBits'(FRAME_MBS - 1)) state <= TRAILER;
                            else begin
                                macroblock <= macroblock + 1'b1;
                                state <= MB_TYPE;
                            end
                        end else sample_index <= sample_index + 1'b1;
                    end
                    MB_TYPE: begin
                        if (byte_data == 8'h0d) state <= MB_ALIGN;
                        else begin
                            done_status <= UNSUPPORTED_MB;
                            state <= DRAIN;
                        end
                    end
                    MB_ALIGN: begin
                        if (byte_data == 0) state <= PCM;
                        else begin
                            done_status <= BAD_RBSP;
                            state <= DRAIN;
                        end
                    end
                    TRAILER: begin
                        if (byte_data != 8'h80) done_status <= BAD_RBSP;
                        else if (!byte_last) done_status <= TRAILING_DATA;
                        state <= byte_last ? REPORT : DRAIN;
                    end
                    default: ;
                endcase
            end
        end
    end
endmodule
