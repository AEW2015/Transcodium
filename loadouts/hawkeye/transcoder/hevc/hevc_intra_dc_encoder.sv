// Progressive 1080p Main HEVC. A 16x16 coding unit uses zero-residual DC
// prediction if every channel meets MAX_ERROR, and uses I_PCM otherwise.
module hevc_intra_dc_encoder #(
    parameter int HEADER_BYTES = 1,
    parameter string HEADER_FILE = "header.hex",
    parameter logic [7:0] MAX_ERROR = 8'd8
) (
    input  logic       clk, reset,
    input  logic       start_valid,
    output logic       start_ready,
    input  logic       sample_valid,
    output logic       sample_ready,
    input  logic [7:0] sample_data,
    output logic       byte_valid,
    input  logic       byte_ready,
    output logic [7:0] byte_data,
    output logic       byte_last
);
    localparam int HeaderIndexWidth = HEADER_BYTES > 1 ? $clog2(HEADER_BYTES) : 1;
    typedef enum logic [4:0] {
        IDLE, HEADER, PREDICT, LOAD, EDGES, PART, PCM_FLAG, FLUSH_PCM, WAIT_PCM, PCM,
        MPM_FLAG, MPM_HIGH, MPM_LOW, CHROMA, CB, CR, LUMA, CTU_END, FLUSH_END, WAIT_END
    } state_t;
    state_t state;

    logic [7:0] header [HEADER_BYTES], samples [384];
    logic [HeaderIndexWidth-1:0] header_index;
    logic [6:0] ctu_x, ctu_y;
    logic [8:0] sample_index;
    logic [127:0] top_y [120], left_y, top_ref_y, left_ref_y, bottom_y, right_y;
    logic [63:0] top_u [120], top_v [120], left_u, left_v, top_ref_u, top_ref_v, left_ref_u, left_ref_v;
    logic [63:0] bottom_u, bottom_v, right_u, right_v;
    logic [127:0] effective_top_y, effective_left_y;
    logic [63:0] effective_top_u, effective_top_v, effective_left_u, effective_left_v;
    logic [7:0] dc_y, dc_u, dc_v, predicted_y, predicted, error;
    logic is_luma, is_v, use_pcm, last_ctu, has_top, has_left;

    logic bin_valid, bin_ready, bin_value, entropy_valid, entropy_last, entropy_ready;
    logic [1:0] bin_kind;
    logic [3:0] bin_context;
    logic [7:0] entropy_byte, raw;
    logic [1:0] zeros;
    logic emulation_byte, advance, finish_pcm, finish_unit;

    initial $readmemh(HEADER_FILE, header);

    function automatic logic [11:0] sum16(input logic [127:0] edge_values);
        logic [11:0] sum;
        sum = 0;
        for (int sample = 0; sample < 16; sample++) sum += 12'(edge_values[8*sample +: 8]);
        return sum;
    endfunction

    function automatic logic [10:0] sum8(input logic [63:0] edge_values);
        logic [10:0] sum;
        sum = 0;
        for (int sample = 0; sample < 8; sample++) sum += 11'(edge_values[8*sample +: 8]);
        return sum;
    endfunction

    function automatic logic [7:0] filter_edge(input logic [7:0] value, dc);
        return 8'((10'(value) + 10'd3 * 10'(dc) + 10'd2) >> 2);
    endfunction

    assign has_left = ctu_x != 0;
    assign has_top = ctu_y != 0;
    assign effective_top_y = has_top ? top_y[ctu_x] : {16{has_left ? left_y[7:0] : 8'd128}};
    assign effective_top_u = has_top ? top_u[ctu_x] : {8{has_left ? left_u[7:0] : 8'd128}};
    assign effective_top_v = has_top ? top_v[ctu_x] : {8{has_left ? left_v[7:0] : 8'd128}};
    assign effective_left_y = has_left ? left_y : {16{has_top ? top_y[ctu_x][7:0] : 8'd128}};
    assign effective_left_u = has_left ? left_u : {8{has_top ? top_u[ctu_x][7:0] : 8'd128}};
    assign effective_left_v = has_left ? left_v : {8{has_top ? top_v[ctu_x][7:0] : 8'd128}};

    always_comb begin
        predicted_y = dc_y;
        case ({sample_index[7:4] == 0, sample_index[3:0] == 0})
            2'b11: predicted_y = 8'((10'(top_ref_y[7:0]) + 10'(left_ref_y[7:0]) + 10'd2 * 10'(dc_y) + 10'd2) >> 2);
            2'b10: predicted_y = filter_edge(top_ref_y[8*sample_index[3:0] +: 8], dc_y);
            2'b01: predicted_y = filter_edge(left_ref_y[8*sample_index[7:4] +: 8], dc_y);
            default: ;
        endcase
    end
    assign is_luma = !sample_index[8];
    assign is_v = sample_index[6];
    assign predicted = is_luma ? predicted_y : is_v ? dc_v : dc_u;
    assign error = sample_data >= predicted ? sample_data - predicted : predicted - sample_data;
    assign last_ctu = ctu_x == 7'd119 && ctu_y == 7'd67;
    assign finish_pcm = state == PCM && advance && sample_index == 9'd383;
    assign finish_unit = state == CTU_END && bin_ready;
    assign start_ready = !reset && state == IDLE;
    assign sample_ready = !reset && state == LOAD;

    assign entropy_ready = byte_ready && !emulation_byte && state != HEADER && state != PCM;
    assign byte_valid = !reset && state != IDLE && (state == HEADER || state == PCM || entropy_valid);
    assign emulation_byte = state != HEADER && zeros == 2 && raw <= 8'h03;
    assign byte_data = emulation_byte ? 8'h03 : raw;
    assign byte_last = byte_valid && state == WAIT_END && entropy_last && !emulation_byte;
    assign advance = byte_valid && byte_ready && !emulation_byte;

    always_comb begin
        case (state)
            HEADER: raw = header[header_index];
            PCM: raw = samples[sample_index];
            default: raw = entropy_byte;
        endcase
        bin_valid = 1;
        bin_kind = 0;
        bin_context = 0;
        bin_value = 0;
        case (state)
            PART: bin_value = 1;            // 2Nx2N
            PCM_FLAG: begin bin_kind = 2; bin_value = use_pcm; end
            MPM_FLAG: begin bin_context = 1; bin_value = 1; end
            MPM_HIGH: begin bin_kind = 1; bin_value = 1; end
            MPM_LOW: bin_kind = 1;          // MPM index 1, DC
            CHROMA: bin_context = 2;        // derived from luma mode
            CB, CR: bin_context = 3;        // zero chroma CBF at depth zero
            LUMA: bin_context = 4;          // zero luma CBF at depth zero
            CTU_END: begin bin_kind = 2; bin_value = last_ctu; end
            FLUSH_PCM, FLUSH_END: begin bin_kind = 3; bin_value = 1; end
            default: bin_valid = 0;
        endcase
    end

    hevc_cabac_writer writer (
        .clk, .reset, .picture_start(start_valid && start_ready), .picture_predicted(1'b0), .restart(finish_pcm),
        .bin_valid, .bin_ready, .bin_kind, .bin_context, .bin_value,
        .byte_valid(entropy_valid), .byte_ready(entropy_ready), .byte_data(entropy_byte), .flush_last(entropy_last)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            zeros <= 0;
        end else begin
            if (byte_valid && byte_ready) begin
                if (state == HEADER || byte_data != 0) zeros <= 0;
                else if (zeros != 2) zeros <= zeros + 1'b1;
            end
            case (state)
                IDLE: if (start_valid) begin
                    header_index <= 0;
                    ctu_x <= 0;
                    ctu_y <= 0;
                    state <= HEADER;
                end
                HEADER: if (advance) begin
                    if (header_index == HeaderIndexWidth'(HEADER_BYTES - 1)) state <= PREDICT;
                    else header_index <= header_index + 1'b1;
                end
                PREDICT: begin
                    top_ref_y <= effective_top_y;
                    left_ref_y <= effective_left_y;
                    dc_y <= 8'((13'(sum16(effective_top_y)) + 13'(sum16(effective_left_y)) + 13'd16) >> 5);
                    dc_u <= 8'((12'(sum8(effective_top_u)) + 12'(sum8(effective_left_u)) + 12'd8) >> 4);
                    dc_v <= 8'((12'(sum8(effective_top_v)) + 12'(sum8(effective_left_v)) + 12'd8) >> 4);
                    use_pcm <= 0;
                    sample_index <= 0;
                    state <= LOAD;
                end
                LOAD: if (sample_valid) begin
                    samples[sample_index] <= sample_data;
                    if (error > MAX_ERROR) use_pcm <= 1;
                    if (is_luma) begin
                        if (sample_index[7:4] == 4'd15) bottom_y[8*sample_index[3:0] +: 8] <= sample_data;
                        if (sample_index[3:0] == 4'd15) right_y[8*sample_index[7:4] +: 8] <= sample_data;
                    end else if (is_v) begin
                        if (sample_index[5:3] == 3'd7) bottom_v[8*sample_index[2:0] +: 8] <= sample_data;
                        if (sample_index[2:0] == 3'd7) right_v[8*sample_index[5:3] +: 8] <= sample_data;
                    end else begin
                        if (sample_index[5:3] == 3'd7) bottom_u[8*sample_index[2:0] +: 8] <= sample_data;
                        if (sample_index[2:0] == 3'd7) right_u[8*sample_index[5:3] +: 8] <= sample_data;
                    end
                    if (sample_index == 9'd383) state <= EDGES;
                    else sample_index <= sample_index + 1'b1;
                end
                EDGES: begin
                    top_y[ctu_x] <= use_pcm ? bottom_y : {{15{dc_y}}, filter_edge(left_ref_y[127:120], dc_y)};
                    left_y <= use_pcm ? right_y : {{15{dc_y}}, filter_edge(top_ref_y[127:120], dc_y)};
                    top_u[ctu_x] <= use_pcm ? bottom_u : {8{dc_u}};
                    top_v[ctu_x] <= use_pcm ? bottom_v : {8{dc_v}};
                    left_u <= use_pcm ? right_u : {8{dc_u}};
                    left_v <= use_pcm ? right_v : {8{dc_v}};
                    sample_index <= 0;
                    state <= PART;
                end
                PART: if (bin_ready) state <= PCM_FLAG;
                PCM_FLAG: if (bin_ready) state <= use_pcm ? FLUSH_PCM : MPM_FLAG;
                FLUSH_PCM: if (bin_ready) state <= WAIT_PCM;
                WAIT_PCM: if (advance && entropy_last) state <= PCM;
                PCM: if (advance) begin
                    sample_index <= sample_index + 1'b1;
                    if (finish_pcm) state <= CTU_END;
                end
                MPM_FLAG: if (bin_ready) state <= MPM_HIGH;
                MPM_HIGH: if (bin_ready) state <= MPM_LOW;
                MPM_LOW: if (bin_ready) state <= CHROMA;
                CHROMA: if (bin_ready) state <= CB;
                CB: if (bin_ready) state <= CR;
                CR: if (bin_ready) state <= LUMA;
                LUMA: if (bin_ready) state <= CTU_END;
                CTU_END: if (finish_unit) begin
                    if (last_ctu) state <= FLUSH_END;
                    else begin
                        ctu_x <= ctu_x + 1'b1;
                        if (ctu_x == 7'd119) begin
                            ctu_x <= 0;
                            ctu_y <= ctu_y + 1'b1;
                        end
                        state <= PREDICT;
                    end
                end
                FLUSH_END: if (bin_ready) state <= WAIT_END;
                WAIT_END: if (advance && entropy_last) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
