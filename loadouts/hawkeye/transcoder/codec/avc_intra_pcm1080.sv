// A lossless Constrained Baseline framing diagnostic. Each picture
// contains one IDR slice of I_PCM macroblocks with deblocking disabled.
// The input supplies each coded macroblock in raster order, Y then U then V,
// with 16x16 Y and 8x8 U/V bytes. The generated header supplies the crop.
module avc_intra_pcm1080 #(
    parameter int FRAME_MBS = 120 * 68
) (
    input  logic       clk,
    input  logic       reset,
    input  logic       start_valid,
    output logic       start_ready,
    input  logic       pixel_valid,
    output logic       pixel_ready,
    input  logic [7:0] pixel_data,
    output logic       byte_valid,
    input  logic       byte_ready,
    output logic [7:0] byte_data,
    output logic       byte_last
);
    `include "avc_intra_pcm_headers.svh"

    localparam int HeaderIndexBits = $clog2(HeaderBytes);
    localparam int MacroblockBits = FRAME_MBS > 1 ? $clog2(FRAME_MBS) : 1;
    typedef enum logic [2:0] {IDLE, HEADER, PCM, MB_TYPE, MB_ALIGN, TRAILER} state_t;
    state_t state;

    logic idr_id;
    logic [HeaderIndexBits-1:0] header_index;
    logic [MacroblockBits-1:0] macroblock;
    logic [8:0] sample_index;
    logic [1:0] zeros;
    logic [7:0] raw_byte;
    logic escape;

    always_comb begin
        raw_byte = 8'h00;
        unique case (state)
            HEADER: raw_byte = idr_id ? Header1[header_index] : Header0[header_index];
            PCM: raw_byte = pixel_data;
            MB_TYPE: raw_byte = 8'h0d;
            TRAILER: raw_byte = 8'h80;
            default: ;
        endcase
        escape = state != HEADER && zeros == 2 && raw_byte < 4;
        start_ready = !reset && state == IDLE;
        pixel_ready = !reset && state == PCM && byte_ready && !escape;
        byte_valid = !reset && state != IDLE && (state != PCM || pixel_valid);
        byte_data = escape ? 8'h03 : raw_byte;
        byte_last = byte_valid && state == TRAILER;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            idr_id <= 1'b0;
            header_index <= '0;
            macroblock <= '0;
            sample_index <= '0;
            zeros <= '0;
        end else if (start_valid && start_ready) begin
            state <= HEADER;
            header_index <= '0;
            macroblock <= '0;
            sample_index <= '0;
            zeros <= '0;
        end else if (byte_valid && byte_ready) begin
            if (byte_data != 0) zeros <= '0;
            else if (zeros != 2) zeros <= zeros + 1'b1;
            if (!escape) begin
                unique case (state)
                    HEADER: begin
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
                    MB_TYPE: state <= MB_ALIGN;
                    MB_ALIGN: state <= PCM;
                    TRAILER: begin
                        state <= IDLE;
                        idr_id <= !idr_id;
                    end
                    default: ;
                endcase
            end
        end
    end
endmodule
