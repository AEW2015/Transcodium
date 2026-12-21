// One 16x16 4:2:0 CTU per transaction. Edges are reconstructed Y[0:15],
// Cb[0:7], Cr[0:7], byte zero in the least significant lane. Input samples
// are 256 Y, 64 Cb, 64 Cr bytes in planar raster order. For the coded bottom
// crop the caller must extend the last visible source row before supplying it.
// A CTU completes when its 24th tagged block is accepted; reconstruction is
// returned with every block so the caller can retain edges for later CTUs.
module p4v2_hevc_residual_ctu_reconstruct #(
    parameter int SAMPLE_BYTES = 1,
    parameter int FIXED_QP = -1
) (
    input logic clk, reset,
    input logic ctu_valid, output logic ctu_ready,
    input logic [5:0] qp,
    input logic has_top, has_left,
    input logic [255:0] top_edges, left_edges,
    input logic sample_valid, output logic sample_ready,
    input logic [8*SAMPLE_BYTES-1:0] sample_data,
    output logic block_valid, input logic block_ready,
    output logic [255:0] levels,
    output logic [127:0] block_reconstruction,
    output logic [1:0] component, quadrant, subblock
);
    typedef enum logic [1:0] {IDLE, LOAD, RUN} state_t;
    state_t state;
    logic [8:0] load_index;
    logic [4:0] block_index, retired_count, retire_index;
    logic score_start_ready, score_issue_valid, score_active, score_done, score_error;
    logic [20:0] score_issue_tag;
    logic [20:0] tag_pipeline [0:13];
    logic [4:0] retire_group_index;
    logic [1:0] retire_component, retire_quadrant, retire_subblock;
    integer tag_stage;
    assign block_index = picked_tag[4:0];
    assign retire_index = tag_pipeline[13][4:0];
    always_comb begin
        if (retire_index < 8) begin
            retire_component = retire_index[0] ? 2 : 1;
            retire_quadrant = retire_index[2:1];
            retire_subblock = 0;
            retire_group_index = 5'd16 + (retire_index[0] ? 5'd4 : 5'd0) + {3'b0,retire_index[2:1]};
        end else begin
            retire_component = 0;
            retire_quadrant = {~retire_index[3],retire_index[2]};
            retire_subblock = retire_index[1:0];
            retire_group_index = {1'b0,retire_quadrant[1],retire_subblock[1],retire_quadrant[0],retire_subblock[0]};
        end
    end
    p4v2_ctu_dag_scoreboard scoreboard (
        .clk, .reset, .start_valid(state==LOAD && source_full[work_bank]), .start_ready(score_start_ready),
        // Both pipeline and scoreboard are synchronously flushed on reset. One CTU at a time,
        // and the next CTU starts only after the final result, so no stale tag can survive.
        .start_epoch(16'd0), .issue_valid(score_issue_valid), .issue_ready(state==RUN && pick_ready),
        .issue_tag(score_issue_tag), .retire_valid(block_valid && block_ready), .retire_tag(tag_pipeline[13]),
        .active(score_active), .done(score_done), .protocol_error(score_error)
    );
    always_ff @(posedge clk) begin
        if (reset) begin
            for (tag_stage=0;tag_stage<14;tag_stage=tag_stage+1) tag_pipeline[tag_stage]<=0;
        end else if (pipe_ready) begin
            tag_pipeline[0] <= operand_tag;
            for (tag_stage=1;tag_stage<14;tag_stage=tag_stage+1) tag_pipeline[tag_stage]<=tag_pipeline[tag_stage-1];
        end
    end
    logic [5:0] saved_qp, luma_qp;
    logic saved_top, saved_left;
    logic [255:0] top_reg, left_reg;
    logic [31:0] bottom_edges [24], right_edges [24];
    logic [1:0] source_full;
    logic write_bank, work_bank;
    logic [4:0] load_block;
    logic [3:0] load_sample;
    logic [1:0] this_component, this_quadrant, this_subblock, block_x, block_y;
    logic [4:0] group_index, edge_base, above_index;
    logic [4:0] top_byte_base, left_byte_base;
    logic [31:0] selected_top, selected_left;
    logic pick_valid, pick_ready, decode_valid, decode_ready, select_valid, select_ready, operand_valid, operand_ready;
    logic [23:0] decode_above_oh, decode_left_oh;
    logic [7:0] decode_top_ext_oh, decode_left_ext_oh;
    logic decode_internal_top, decode_internal_left, decode_has_top, decode_has_left, decode_luma;
    logic [5:0] decode_qp;
    logic [20:0] decode_tag;
    logic [127:0] selected_samples;
    logic [31:0] selected_top_internal, selected_left_internal, selected_top_external, selected_left_external;
    integer mux_index;
    logic [20:0] picked_tag;
    logic [127:0] select_samples, operand_samples, operand_prediction, predicted;
    logic [31:0] select_top, select_left;
    logic select_has_top, select_has_left, select_luma, operand_luma;
    logic [5:0] select_qp, operand_qp;
    logic [20:0] select_tag, operand_tag;
    logic [7:0] above [0:3], left [0:3];
    logic [9:0] top_sum, left_sum;
    logic [10:0] total_sum;
    logic [7:0] dc;
    logic [9:0] filtered;
    integer i,j;
    logic pipe_ready, pipe_valid;
    logic [255:0] pipe_levels;
    logic [127:0] pipe_recon;

    // 8-bit 4:2:0 chroma QP mapping, zero chroma offsets.
    function automatic [5:0] chroma_qp(input [5:0] q);
        case(q)
            30:chroma_qp=29; 31:chroma_qp=30; 32:chroma_qp=31;
            33:chroma_qp=32; 34,35:chroma_qp=33; 36,37:chroma_qp=34;
            38,39:chroma_qp=35; 40,41:chroma_qp=36;
            42,43:chroma_qp=37;
            default:chroma_qp=(q>43) ? q-6 : q;
        endcase
    endfunction

    // The 4-byte path uses one independent RAM per row of the 4x4 block.
    // Fold the two CTU buffers into the high bit of a 6-bit word address.
    // When a block is being issued its bank is full, so a simultaneous
    // sample write always targets the other bank. The read occurs on the
    // existing decode handshake. Hold the result on downstream stalls.
    localparam int SOURCE_BITS = 8*SAMPLE_BYTES;
    wire [5:0] source_write_addr = {write_bank,load_block};
    wire [5:0] source_read_addr = {work_bank,group_index};
    for (genvar row=0; row<16/SAMPLE_BYTES; row++) begin : sample_rows
        (* ramstyle = "M20K" *) logic [SOURCE_BITS-1:0] words [0:63];
        logic [SOURCE_BITS-1:0] samples;
        wire push = sample_valid && sample_ready && load_sample == 4'(row*SAMPLE_BYTES);
        always_ff @(posedge clk) begin
            if (push) words[source_write_addr] <= sample_data;
            if (decode_ready && pick_valid) samples <= words[source_read_addr];
        end
        assign selected_samples[row*SOURCE_BITS +: SOURCE_BITS] = samples;
    end

    // First cut: select the source and already committed edge bytes. All
    // indices are block-sized rather than implementation-width integers.
    always_comb begin
        if (block_index < 8) begin
            this_component = block_index[0] ? 2 : 1;
            this_quadrant = block_index[2:1];
            this_subblock = 0;
            block_x = {1'b0,this_quadrant[0]};
            block_y = {1'b0,this_quadrant[1]};
            group_index = 5'd16 + (block_index[0] ? 5'd4 : 5'd0) + {3'b0,this_quadrant};
            edge_base = block_index[0] ? 5'd24 : 5'd16;
            above_index = group_index - 5'd2;
        end else begin
            this_component = 0;
            this_quadrant = {~block_index[3],block_index[2]};
            this_subblock = block_index[1:0];
            block_x = {this_quadrant[0],this_subblock[0]};
            block_y = {this_quadrant[1],this_subblock[1]};
            group_index = {1'b0,block_y,block_x};
            edge_base = 0;
            above_index = group_index - 5'd4;
        end
        top_byte_base = edge_base + {1'b0,block_x,2'b00};
        left_byte_base = edge_base + {1'b0,block_y,2'b00};
        selected_top_internal = 0;
        selected_left_internal = 0;
        selected_top_external = 0;
        selected_left_external = 0;
        // Registered one-hot indices split tag decoding from the fanout into
        // edge muxes, while each selected parent remains committed.
        for (mux_index=0; mux_index<24; mux_index=mux_index+1) begin
            selected_top_internal = selected_top_internal | (bottom_edges[mux_index] & {32{decode_above_oh[mux_index]}});
            selected_left_internal = selected_left_internal | (right_edges[mux_index] & {32{decode_left_oh[mux_index]}});
        end
        for (mux_index=0; mux_index<8; mux_index=mux_index+1) begin
            selected_top_external = selected_top_external | (top_reg[32*mux_index +: 32] & {32{decode_top_ext_oh[mux_index]}});
            selected_left_external = selected_left_external | (left_reg[32*mux_index +: 32] & {32{decode_left_ext_oh[mux_index]}});
        end
        selected_top = decode_internal_top ? selected_top_internal : selected_top_external;
        selected_left = decode_internal_left ? selected_left_internal : selected_left_external;
    end
    assign operand_ready = !operand_valid || pipe_ready;
    assign select_ready = !select_valid || operand_ready;
    assign decode_ready = !decode_valid || select_ready;
    assign pick_ready = !pick_valid || decode_ready;
    always_ff @(posedge clk) begin
        if (reset) begin
            pick_valid <= 0;
            decode_valid <= 0;
            select_valid <= 0;
            operand_valid <= 0;
        end else begin
            // Separate the priority chain from source and edge selection.
            if (pick_ready) begin
                pick_valid <= state==RUN && score_issue_valid;
                if (state==RUN && score_issue_valid) picked_tag <= score_issue_tag;
            end
            if (decode_ready) begin
                decode_valid <= pick_valid;
                if (pick_valid) begin
                    decode_above_oh <= 24'b1 << above_index;
                    decode_left_oh <= 24'b1 << (group_index-5'd1);
                    decode_top_ext_oh <= 8'b1 << top_byte_base[4:2];
                    decode_left_ext_oh <= 8'b1 << left_byte_base[4:2];
                    decode_internal_top <= block_y != 0;
                    decode_internal_left <= block_x != 0;
                    decode_has_top <= (block_y != 0) || saved_top;
                    decode_has_left <= (block_x != 0) || saved_left;
                    decode_luma <= this_component == 0;
                    decode_qp <= this_component == 0 ? luma_qp : chroma_qp(luma_qp);
                    decode_tag <= picked_tag;
                end
            end
            if (select_ready) begin
                select_valid <= decode_valid;
                if (decode_valid) begin
                    select_samples <= selected_samples;
                    select_top <= selected_top;
                    select_left <= selected_left;
                    select_has_top <= decode_has_top;
                    select_has_left <= decode_has_left;
                    select_luma <= decode_luma;
                    select_qp <= decode_qp;
                    select_tag <= decode_tag;
                end
            end
            if (operand_ready) begin
                operand_valid <= select_valid;
                if (select_valid) begin
                    operand_samples <= select_samples;
                    operand_prediction <= predicted;
                    operand_luma <= select_luma;
                    operand_qp <= select_qp;
                    operand_tag <= select_tag;
                end
            end
        end
    end
    // Second cut: boundary extension and narrowly sized DC arithmetic.
    always_comb begin
        for (i=0; i<4; i=i+1) begin
            above[i] = select_has_top ? select_top[8*i +: 8] :
                       select_has_left ? select_left[7:0] : 8'd128;
            left[i] = select_has_left ? select_left[8*i +: 8] : above[0];
        end
        top_sum = {2'b0,above[0]} + {2'b0,above[1]} + {2'b0,above[2]} + {2'b0,above[3]};
        left_sum = {2'b0,left[0]} + {2'b0,left[1]} + {2'b0,left[2]} + {2'b0,left[3]};
        total_sum = {1'b0,top_sum} + {1'b0,left_sum} + 11'd4;
        dc = total_sum[10:3];
        predicted = 0;
        filtered = 0;
        for (j=0; j<4; j=j+1) begin
            for (i=0; i<4; i=i+1) begin
                filtered = {2'b0,dc} << 2;
                if (select_luma) begin
                    if (j==0) filtered = {2'b0,above[i]} + ({2'b0,dc} << 1) + {2'b0,dc} + 10'd2;
                    if (i==0) filtered = {2'b0,left[j]} + ({2'b0,dc} << 1) + {2'b0,dc} + 10'd2;
                    if (i==0 && j==0) filtered = {2'b0,above[0]} + {2'b0,left[0]} + ({2'b0,dc} << 1) + 10'd2;
                end
                predicted[(j*4+i)*8 +: 8] = filtered[9:2];
            end
        end
    end
    // Store input in 4x4 layout while accepting the reader's planar raster order.
    assign load_block = !load_index[8] ? {1'b0, load_index[7:6], load_index[3:2]} :
                        (load_index[6] ? 5'd20 : 5'd16) + {3'b0, load_index[5], load_index[2]};
    assign load_sample = !load_index[8] ? {load_index[5:4], load_index[1:0]} :
                         {load_index[4:3], load_index[1:0]};
    assign luma_qp = FIXED_QP < 0 ? saved_qp : 6'(FIXED_QP);
    assign ctu_ready=(state==IDLE);
    assign sample_ready = !reset && !source_full[write_bank];
    assign block_valid = state == RUN && pipe_valid;
    assign levels = pipe_levels;
    assign block_reconstruction = pipe_recon;
    assign component = retire_component;
    assign quadrant = retire_quadrant;
    assign subblock = retire_subblock;
    p4v2_hevc_residual_4x4_pipeline #(.FIXED_QP(FIXED_QP)) residual (
        .clk(clk), .reset(reset), .in_valid(state==RUN && operand_valid), .in_ready(pipe_ready),
        .samples(operand_samples), .prediction(operand_prediction), .qp(operand_qp),
        .luma(operand_luma), .out_valid(pipe_valid), .out_ready(state == RUN && block_ready),
        .levels(pipe_levels), .reconstruction(pipe_recon)
    );
    always_ff @(posedge clk) begin
        if (reset) begin
            state<=IDLE; retired_count<=0;
            saved_qp<=0; saved_top<=0; saved_left<=0; top_reg<=0; left_reg<=0;
        end else case(state)
            IDLE: if (ctu_valid) begin
                saved_qp<=qp; saved_top<=has_top; saved_left<=has_left;
                top_reg<=top_edges; left_reg<=left_edges;
                state<=LOAD;
            end
            LOAD: if (source_full[work_bank] && score_start_ready) begin retired_count<=0; state<=RUN; end
            RUN: if (block_valid && block_ready) begin
                bottom_edges[retire_group_index] <= pipe_recon[127:96];
                right_edges[retire_group_index] <= {
                    pipe_recon[127:120], pipe_recon[95:88], pipe_recon[63:56], pipe_recon[31:24]
                };
                if (retired_count==23) state<=IDLE;
                else retired_count<=retired_count+1'b1;
            end
            default: state<=IDLE;
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            load_index <= 0;
            write_bank <= 0;
            work_bank <= 0;
            source_full <= 0;
        end else begin
            if (sample_valid && sample_ready) begin
                if (load_index == 9'(384 - SAMPLE_BYTES)) begin
                    source_full[write_bank] <= 1;
                    write_bank <= !write_bank;
                    load_index <= 0;
                end else load_index <= load_index + 9'(SAMPLE_BYTES);
            end
            if (block_valid && block_ready && retired_count == 23) begin
                source_full[work_bank] <= 0;
                work_bank <= !work_bank;
            end
        end
    end
endmodule
