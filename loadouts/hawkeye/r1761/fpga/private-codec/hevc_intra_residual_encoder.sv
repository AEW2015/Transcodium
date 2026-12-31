// Experimental all-intra Main encoder for planar 16x16 CTU samples.
// HEADER_FILE contains VPS/SPS/PPS and one byte-aligned IDR slice prefix.
module p4v2_hevc_intra_residual_encoder #(
    parameter int CTUS_WIDE = 120,
    parameter int CTUS_HIGH = 68,
    parameter int QP = 24,
    parameter int SAMPLE_BYTES = 1,
    parameter int HEADER_BYTES = 1,
    parameter string HEADER_FILE = "header.hex"
) (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic sample_valid,
    output logic sample_ready,
    input  logic [8*SAMPLE_BYTES-1:0] sample_data,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last
);
    localparam int XWidth = CTUS_WIDE > 1 ? $clog2(CTUS_WIDE) : 1;
    localparam int YWidth = CTUS_HIGH > 1 ? $clog2(CTUS_HIGH) : 1;
    localparam int HeaderWidth = HEADER_BYTES > 1 ? $clog2(HEADER_BYTES) : 1;
    typedef enum logic [2:0] {IDLE, HEADER, EDGE_FETCH, CTU_START, CTU_RUN, EDGE_PUBLISH, WAIT_END} state_t;
    state_t state;
    logic [7:0] header [HEADER_BYTES];
    logic [HeaderWidth-1:0] header_index;
    logic [XWidth-1:0] ctu_x;
    logic [YWidth-1:0] ctu_y;
    logic [255:0] top_ram [CTUS_WIDE];
    logic [255:0] previous_top, next_top, left_edge;
    logic [4:0] block_index;
    logic [1:0] component, quadrant, subblock;
    logic [1:0] block_x, block_y, edge_block;
    logic [4:0] plane_offset, edge_x, edge_y;
    logic [255:0] levels;
    logic [127:0] block_reconstruction;
    logic picture_start, ctu_ready, block_valid, block_ready, last_ctu;
    logic raw_valid, raw_ready, raw_last, escape_byte;
    logic [7:0] raw_byte;
    logic [1:0] zero_bytes;

    initial $readmemh(HEADER_FILE, header);

    assign start_ready = !reset && state == IDLE;
    assign picture_start = start_valid && start_ready;
    assign last_ctu = ctu_x == XWidth'(CTUS_WIDE - 1) && ctu_y == YWidth'(CTUS_HIGH - 1);
    assign block_x = component == 0 ? {quadrant[0], subblock[0]} : {1'b0, quadrant[0]};
    assign block_y = component == 0 ? {quadrant[1], subblock[1]} : {1'b0, quadrant[1]};
    assign edge_block = component == 0 ? 2'd3 : 2'd1;
    assign plane_offset = component == 0 ? 5'd0 : component == 1 ? 5'd16 : 5'd24;
    assign edge_x = plane_offset + {1'b0, block_x, 2'b00};
    assign edge_y = plane_offset + {1'b0, block_y, 2'b00};

    assign byte_valid = !reset && state != IDLE && (state == HEADER || raw_valid);
    assign escape_byte = state != HEADER && zero_bytes == 2 && raw_byte <= 8'h03;
    assign byte_data = state == HEADER ? header[header_index] : escape_byte ? 8'h03 : raw_byte;
    assign raw_ready = !reset && state != IDLE && state != HEADER && byte_ready && !escape_byte;
    assign byte_last = byte_valid && state == WAIT_END && raw_last && !escape_byte;

    p4v2_hevc_residual_ctu_reconstruct #(.SAMPLE_BYTES(SAMPLE_BYTES), .FIXED_QP(QP)) reconstruct (
        .clk, .reset, .ctu_valid(state == CTU_START), .ctu_ready, .qp(6'(QP)),
        .has_top(ctu_y != 0), .has_left(ctu_x != 0),
        .top_edges(previous_top), .left_edges(left_edge),
        .sample_valid, .sample_ready, .sample_data,
        .block_valid, .block_ready, .levels, .block_reconstruction, .component, .quadrant, .subblock
    );
    p4v2_hevc_residual_ctu_entropy #(.RESIDUAL_QP(QP)) entropy (
        .clk, .reset, .picture_start, .block_valid, .last_ctu, .levels, .component, .quadrant, .subblock,
        .block_ready, .byte_valid(raw_valid), .byte_ready(raw_ready), .byte_data(raw_byte), .flush_last(raw_last)
    );

    always_ff @(posedge clk) begin
        if (state == EDGE_FETCH) previous_top <= top_ram[ctu_x];
        if (state == EDGE_PUBLISH) top_ram[ctu_x] <= next_top;
        if (block_valid && block_ready) begin
            if (block_y == edge_block) next_top[8 * edge_x +: 32] <= block_reconstruction[127:96];
            if (block_x == edge_block)
                left_edge[8 * edge_y +: 32] <= {
                    block_reconstruction[127:120], block_reconstruction[95:88],
                    block_reconstruction[63:56], block_reconstruction[31:24]
                };
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            zero_bytes <= 0;
        end else begin
            if (byte_valid && byte_ready) begin
                if (state == HEADER || byte_data != 0) zero_bytes <= 0;
                else if (zero_bytes != 2) zero_bytes <= zero_bytes + 1'b1;
            end
            case (state)
                IDLE: if (picture_start) begin
                    header_index <= 0;
                    ctu_x <= 0;
                    ctu_y <= 0;
                    state <= HEADER;
                end
                HEADER: if (byte_ready) begin
                    if (header_index == HeaderWidth'(HEADER_BYTES - 1)) state <= EDGE_FETCH;
                    else header_index <= header_index + 1'b1;
                end
                EDGE_FETCH: state <= CTU_START;
                CTU_START: if (ctu_ready) begin
                    block_index <= 0;
                    state <= CTU_RUN;
                end
                CTU_RUN: if (block_valid && block_ready) begin
                    block_index <= block_index + 1'b1;
                    if (block_index == 23) state <= EDGE_PUBLISH;
                end
                EDGE_PUBLISH: begin
                    if (last_ctu) state <= WAIT_END;
                    else begin
                        if (ctu_x == XWidth'(CTUS_WIDE - 1)) begin
                            ctu_x <= 0;
                            ctu_y <= ctu_y + 1'b1;
                        end else ctu_x <= ctu_x + 1'b1;
                        state <= EDGE_FETCH;
                    end
                end
                WAIT_END: if (byte_ready && byte_last) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
