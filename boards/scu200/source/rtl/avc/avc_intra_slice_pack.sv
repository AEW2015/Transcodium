// Fixed Baseline IDR slice header and I_NxN macroblock syntax for the QP26 proof.
// The caller supplies residual bits in slice order and starts each macroblock.
module avc_intra_slice_pack (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic idr_pic_id,
    input  logic macroblock_valid,
    output logic macroblock_ready,
    input  logic residual_valid, residual_bit,
    output logic residual_ready,
    input  logic finish_valid,
    output logic finish_ready,
    output logic out_valid, out_last,
    input  logic out_ready,
    output logic [7:0] out_data
);
    typedef enum logic [2:0] {IDLE, SLICE_HEADER, MB_HEADER, RESIDUAL, STOP_BIT, ALIGN, DRAIN} state_t;
    state_t state;
    logic [17:0] header;
    logic [4:0] remaining;
    logic [6:0] partial;
    logic [2:0] bit_count;
    logic [7:0] byte_data;
    logic byte_valid, byte_last, nal_ready, nal_start_ready;
    logic emit, value, can_emit, final_bit;

    assign start_ready = state == IDLE && nal_start_ready;
    // Commands are accepted only between residual blocks.
    assign finish_ready = state == RESIDUAL && !residual_valid;
    assign macroblock_ready = finish_ready && !finish_valid;
    assign can_emit = !byte_valid || nal_ready;
    assign residual_ready = state == RESIDUAL && can_emit;
    assign final_bit = bit_count == 7 && (state == STOP_BIT || state == ALIGN);

    always_comb begin
        emit = 1;
        value = 0;
        case (state)
            SLICE_HEADER: value = header[remaining - 1'b1];
            MB_HEADER, STOP_BIT: value = 1;
            RESIDUAL: begin
                emit = residual_valid;
                value = residual_bit;
            end
            ALIGN: value = 0;
            default: emit = 0;
        endcase
    end

    avc_annexb_nal annex_b (
        .clk, .reset,
        .start_valid(start_valid && start_ready), .start_ready(nal_start_ready),
        .nal_header(8'h65), .in_valid(byte_valid), .in_last(byte_last),
        .in_ready(nal_ready), .in_data(byte_data), .out_valid, .out_last, .out_ready, .out_data
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            header <= 0;
            remaining <= 0;
            partial <= 0;
            bit_count <= 0;
            byte_valid <= 0;
            byte_last <= 0;
        end else begin
            if (byte_valid && nal_ready) byte_valid <= 0;
            if (emit && can_emit) begin
                partial <= {partial[5:0], value};
                bit_count <= bit_count + 1'b1;
                if (bit_count == 7) begin
                    byte_data <= {partial, value};
                    byte_valid <= 1;
                    byte_last <= final_bit;
                end
            end
            case (state)
                IDLE: if (start_valid && start_ready) begin
                    // first_mb=0, I slice, PPS 0, frame_num=0, idr_pic_id,
                    // no reference marking options, QP delta=0, disable_deblocking=1.
                    header <= idr_pic_id ? 18'h2e08a : 18'h0b84a;
                    remaining <= idr_pic_id ? 5'd18 : 5'd16;
                    state <= SLICE_HEADER;
                end
                SLICE_HEADER, MB_HEADER: if (can_emit) begin
                    remaining <= remaining - 1'b1;
                    if (remaining == 1) state <= RESIDUAL;
                end
                RESIDUAL: begin
                    if (finish_valid && finish_ready) state <= STOP_BIT;
                    else if (macroblock_valid && macroblock_ready) begin
                        // I_NxN, 16 DC predicted modes, chroma DC, CBP 47, QP delta=0.
                        remaining <= 5'd20;
                        state <= MB_HEADER;
                    end
                end
                STOP_BIT, ALIGN: if (can_emit) state <= final_bit ? DRAIN : ALIGN;
                DRAIN: if (out_valid && out_ready && out_last) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
