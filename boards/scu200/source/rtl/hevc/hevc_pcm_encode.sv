`timescale 1ns/1ps

// HEVC Main IDR_N_LP, one I_PCM slice per 1920x1080 picture. Input layout is
// 256 Y, 64 Cb, then 64 Cr bytes for each of 120x68 coded blocks. The caller
// supplies the padded bottom rows and commits the picture after validation.
module hevc_pcm_encode (
    input logic clk, reset,
    input logic in_valid, picture_commit,
    input logic [7:0] in_data,
    output logic in_ready,
    input logic out_ready,
    output logic out_valid, out_last,
    output logic [7:0] out_data
);
    localparam int BLOCKS = 120 * 68;
    localparam int PREFIX_BYTES = 81;
    // Annex B VPS, SPS, PPS and the byte-aligned IDR slice header. The coded
    // height is 1088 with an eight-line crop. See hevc_pcm_fixture.py.
    localparam logic [PREFIX_BYTES*8-1:0] PREFIX = {
        168'h0000000140010c01ffff214000000300b000000300,
        168'h000300ba702400000001420101214000000300b000,
        168'h000300000300baa003c0801107cbdd6f1775c10000,
        144'h00014401c07180a480000000012801ec1940
    };
    // HEVC Table 9-46, range column 3, probability states 15..62.
    localparam logic [7:0] LPS [0:47] = '{
        8'd110, 8'd104, 8'd99, 8'd94, 8'd89, 8'd85, 8'd80, 8'd76,
        8'd72, 8'd69, 8'd65, 8'd62, 8'd59, 8'd56, 8'd53, 8'd50,
        8'd48, 8'd45, 8'd43, 8'd41, 8'd39, 8'd37, 8'd35, 8'd33,
        8'd31, 8'd30, 8'd28, 8'd27, 8'd25, 8'd24, 8'd23, 8'd22,
        8'd21, 8'd20, 8'd19, 8'd18, 8'd17, 8'd16, 8'd15, 8'd14,
        8'd14, 8'd13, 8'd12, 8'd12, 8'd11, 8'd11, 8'd10, 8'd9
    };

    typedef enum logic [2:0] {IDLE, HEADER, PCM_PREFIX, PCM_ALIGN, SAMPLES,
                              WAIT_COMMIT, SLICE_END, SLICE_ALIGN} state_t;
    state_t state;
    logic [6:0] header_index;
    logic [12:0] block_index;
    logic [8:0] sample_index;
    logic [5:0] probability;
    logic [1:0] zeros;
    logic [7:0] rbsp;
    logic escape_byte;

    // CABAC restarts at range 510 after every PCM block. A preceding zero
    // end_of_slice_segment_flag costs two range units. Each 16x16 CU codes
    // part_mode=2Nx2N as the MPS and then terminates with pcm_flag=1.
    // This single MPS decision keeps range above 255, so no renormalization
    // occurs before termination. Emit the two byte-aligned termination bytes.
    wire [8:0] pcm_offset = (block_index == 0 ? 9'd508 : 9'd506) - 9'(LPS[probability]);
    wire transfer = out_valid && out_ready;

    always_comb begin
        out_valid = !reset && state != IDLE && state != WAIT_COMMIT &&
                    (state != SAMPLES || in_valid);
        case (state)
            HEADER: rbsp = PREFIX[(PREFIX_BYTES - 1 - int'(header_index))*8+:8];
            PCM_PREFIX: rbsp = pcm_offset[8:1];
            SAMPLES: rbsp = in_data;
            SLICE_END: rbsp = 8'hfe;
            default: rbsp = 8'h80;
        endcase
        escape_byte = state != HEADER && zeros == 2 && rbsp < 4;
        out_data = escape_byte ? 8'h03 : rbsp;
        in_ready = !reset && state == SAMPLES && out_ready && !escape_byte;
        out_last = out_valid && state == SLICE_ALIGN;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            header_index <= 0;
            block_index <= 0;
            sample_index <= 0;
            probability <= 0;
            zeros <= 0;
        end else if (state == IDLE) begin
            if (in_valid) state <= HEADER;
        end else if (state == WAIT_COMMIT) begin
            if (picture_commit) state <= SLICE_END;
        end else if (transfer) begin
            zeros <= state != HEADER && !escape_byte && rbsp == 0 ? zeros + 1'b1 : 2'd0;
            if (!escape_byte) begin
                case (state)
                    HEADER: if (header_index == 7'(PREFIX_BYTES - 1)) begin
                        header_index <= 0;
                        state <= PCM_PREFIX;
                    end else header_index <= header_index + 1'b1;
                    PCM_PREFIX: state <= PCM_ALIGN;
                    PCM_ALIGN: state <= SAMPLES;
                    SAMPLES: if (sample_index == 383) begin
                        sample_index <= 0;
                        if (block_index == 13'(BLOCKS - 1)) begin
                            block_index <= 0;
                            probability <= 0;
                            state <= WAIT_COMMIT;
                        end else begin
                            block_index <= block_index + 1'b1;
                            if (probability < 47) probability <= probability + 1'b1;
                            state <= PCM_PREFIX;
                        end
                    end else sample_index <= sample_index + 1'b1;
                    SLICE_END: state <= SLICE_ALIGN;
                    SLICE_ALIGN: state <= IDLE;
                    default: state <= IDLE;
                endcase
            end
        end
    end
endmodule
