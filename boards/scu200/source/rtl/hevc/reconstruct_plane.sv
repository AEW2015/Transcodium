`timescale 1ns/1ps

module hevc_natural_reconstruct_plane #(
    parameter bit CHROMA = 0,
    localparam int MIN_LOG2 = CHROMA ? 3 : 4,
    localparam int MAX_LOG2 = MIN_LOG2+1
) (
    input logic clk, reset,
    input logic tu_valid,
    output logic tu_ready,
    input logic tu_coded,
    input logic [12:0] tu_x, tu_y,
    input logic [2:0] tu_log2_size,
    input logic [5:0] tu_mode, luma_qp,
    input logic strong_smoothing,
    input logic coeff_valid, coeff_done,
    output logic coeff_ready,
    input logic [4:0] coeff_x, coeff_y,
    input logic signed [15:0] coeff_level,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [12:0] pixel_x, pixel_y,
    output logic [31:0] pixel,
    output logic pixel_last
);
    typedef enum logic [2:0] {IDLE, EDGES, PREPARE, RASTER, DRAIN} state_t;
    state_t state;
    logic [12:0] origin_x, origin_y;
    logic [5:0] mode;
    logic [2:0] extent_log2;
    logic [5:0] side;
    logic [4:0] x, y, angular_x, angular_y;
    logic [519:0] top_edge, left_edge, top_q, left_q;
    logic edges_valid, angular_valid, angular_last, angular_ready;
    logic [31:0] angular_pixel;
    logic big, coded, finish_pending;
    logic quant_ready, dequant_valid, dequant_ready;
    logic [4:0] dequant_x, dequant_y;
    logic signed [15:0] dequant_level;
    logic [1:0] start_ready, levels_ready, finish_ready, residual_valid, residual_ready;
    logic [255:0] residuals [0:1];
    logic [1:0] residual_group;
    logic [63:0] group_residual;
    logic [7:0] dc, dc_next;
    logic dc_pending;
    logic [3:0] pipe_valid, pipe_last;
    logic [12:0] pipe_x [0:3], pipe_y [0:3];
    logic [63:0] pipe_residual [0:2];
    logic [31:0] angular_q;
    logic [31:0] reference_top;
    logic [7:0] reference_left, reference_right, reference_bottom;
    logic [5:0] weight_l, weight_r, weight_t, weight_b;
    logic [13:0] horizontal_left, horizontal_right, vertical_bottom;
    logic signed [8:0] slope;
    logic [12:0] vertical_top [0:3];
    logic [7:0] flat_dc [0:3], prediction [0:3];
    logic [31:0] dc_pairs [0:7];
    logic dc_first_x, dc_first_y;
    wire kick = tu_valid && tu_ready;
    wire take_pixel = pixel_valid && pixel_ready;
    logic cache_write_valid;
    logic [12:0] cache_write_x, cache_write_y;
    logic [31:0] cache_write_data;
    wire is_angular = mode >= 2;
    wire transform_finish = finish_pending && !dequant_valid;
    wire last_group = CHROMA ? (!big || residual_group == 1) :
                                                 (big ? (&residual_group) : residual_group == 1);
    assign tu_ready = !reset && state == IDLE && angular_ready && quant_ready && (&start_ready);
    assign dequant_ready = levels_ready[big];
    assign side = 6'd1 << extent_log2;
    assign group_residual = coded ? residuals[big][64*residual_group+:64] : '0;
    wire advance = !pipe_valid[3] || pixel_ready;
    wire issue_valid = state == RASTER && (!coded || residual_valid[big]) &&
                       (!is_angular || angular_valid);
    wire issue = issue_valid && advance;
    wire issue_last = is_angular ? angular_last : x == (side-6'd4) && y == (side-6'd1);
    assign residual_ready[0] = !big && issue && last_group;
    assign residual_ready[1] = big && issue && last_group;
    assign pixel_valid = pipe_valid[3] && !reset;
    assign pixel_x = pipe_x[3];
    assign pixel_y = pipe_y[3];
    assign pixel_last = pipe_last[3];

    hevc_inverse_quant quantizer (
        .clk, .reset, .config_valid(kick), .config_ready(quant_ready),
        .luma_qp, .chroma(CHROMA), .chroma_offset(7'sd0), .log2_size(tu_log2_size),
        .coeff_valid(coeff_valid && coded), .coeff_ready, .coeff_x, .coeff_y, .coeff_level,
        .dequant_valid, .dequant_ready, .dequant_x, .dequant_y, .dequant_level
    );
    for (genvar which=0; which<2; which++) begin : transform_sizes
        localparam int AXIS = MIN_LOG2+which;
        localparam int LANES = 1 << (AXIS-1);
        wire [16*LANES-1:0] packed_residual;
        assign residuals[which] = 256'(packed_residual);
        hevc_inverse_transform_lanes #(.SIZE(1<<AXIS), .LANES(LANES)) transform (
            .clk, .reset,
            .start_valid(kick && tu_coded && tu_log2_size == 3'(AXIS)), .start_ready(start_ready[which]),
            .coeff_valid(dequant_valid && big == 1'(which)), .coeff_ready(levels_ready[which]),
            .coeff_x(dequant_x[AXIS-1:0]), .coeff_y(dequant_y[AXIS-1:0]), .coeff(dequant_level),
            .finish_valid(transform_finish && big == 1'(which)), .finish_ready(finish_ready[which]),
            .residual_valid(residual_valid[which]), .residual_ready(residual_ready[which]),
            .residual(packed_residual), .residual_last()
        );
    end

    // The last accepted beat writes while the next TU is admitted. Its
    // cache request follows only after the edge request has been prepared.
    always_ff @(posedge clk) begin
        cache_write_valid <= take_pixel;
        cache_write_x <= pixel_x;
        cache_write_y <= pixel_y;
        cache_write_data <= pixel;
    end

    hevc_natural_intra_edges #(.WIDTH(CHROMA ? 1920 : 3840), .HEIGHT(CHROMA ? 1080 : 2160),
                               .MIN_LOG2(MIN_LOG2)) references (
        .clk, .reset,
        .start(kick), .origin_x, .origin_y, .log2_size(extent_log2), .mode, .strong_smoothing,
        .write_valid(cache_write_valid), .write_x(cache_write_x), .write_y(cache_write_y),
        .write_data(cache_write_data),
        .edges_valid, .top_edge, .left_edge
    );

    hevc_angular4 #(.PIPELINED(1)) angular (
        .clk, .reset, .start_valid(state == PREPARE && is_angular), .start_ready(angular_ready),
        .mode, .log2_size(extent_log2), .chroma(CHROMA), .top_edge(top_q), .left_edge(left_q),
        .pixel_valid(angular_valid), .pixel_ready(issue), .pixel_x(angular_x), .pixel_y(angular_y),
        .pixel(angular_pixel), .pixel_last(angular_last)
    );

    for (genvar group_index=0; group_index<8; group_index++) begin : dc_groups
        always_ff @(posedge clk) begin
            if (state == PREPARE) begin
                int sum;
                sum = 0;
                for (int tap=1; tap<=4; tap++)
                    if (4*group_index+tap <= int'(side))
                        sum += int'(top_q[8*(4*group_index+tap)+:8])+
                               int'(left_q[8*(4*group_index+tap)+:8]);
                dc_pairs[group_index] <= 32'(sum);
            end
        end
    end

    always_comb begin
        logic [14:0] sum;
        sum = 15'(side);
        for (int g=0; g<8; g++)
            sum += 15'(dc_pairs[g]);
        dc_next = 8'(sum >> (extent_log2+1'b1));
    end

    // PREPARE writes the partial sums. The following edge can capture
    // their DC average while the first raster beat captures its references.
    always_ff @(posedge clk) begin
        if (reset)
            dc_pending <= 0;
        else begin
            dc_pending <= state == PREPARE && mode == 6'd1;
            if (dc_pending) dc <= dc_next;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) pipe_valid <= '0;
        else if (advance) begin
            pipe_valid <= {pipe_valid[2:0],issue_valid};
            pipe_last <= {pipe_last[2:0],issue_last};
            pipe_x[0] <= origin_x+13'(is_angular ? angular_x : x);
            pipe_y[0] <= origin_y+13'(is_angular ? angular_y : y);
            for (int i=1; i<4; i++) begin
                pipe_x[i] <= pipe_x[i-1];
                pipe_y[i] <= pipe_y[i-1];
            end
            pipe_residual[0] <= group_residual;
            pipe_residual[1] <= pipe_residual[0];
            pipe_residual[2] <= pipe_residual[1];
            angular_q <= angular_pixel;
            reference_top <= top_q[8*(int'(x)+1)+:32];
            reference_left <= left_q[8*(int'(y)+1)+:8];
            reference_right <= top_q[8*(int'(side)+1)+:8];
            reference_bottom <= left_q[8*(int'(side)+1)+:8];
            weight_l <= side-6'd1-{1'b0,x};
            weight_r <= {1'b0,x}+6'd1;
            weight_t <= side-6'd1-{1'b0,y};
            weight_b <= {1'b0,y}+6'd1;
            dc_first_x <= x == 0;
            dc_first_y <= y == 0;

            horizontal_left <= weight_l*reference_left;
            horizontal_right <= weight_r*reference_right;
            vertical_bottom <= weight_b*reference_bottom;
            slope <= $signed({1'b0,reference_right})-$signed({1'b0,reference_left});
            for (int lane=0; lane<4; lane++) begin
                logic [9:0] dc_sum;
                logic [14:0] planar_sum;
                logic signed [16:0] mixed;
                vertical_top[lane] <= weight_t*reference_top[8*lane+:8];
                dc_sum = {dc,2'b00};
                if (!CHROMA && extent_log2 < 5) begin
                    case ({dc_first_x && lane == 0,dc_first_y})
                        2'b11: dc_sum = 10'(reference_left)+10'(reference_top[8*lane+:8])+2*10'(dc)+10'd2;
                        2'b10: dc_sum = 10'(reference_left)+3*10'(dc)+10'd2;
                        2'b01: dc_sum = 10'(reference_top[8*lane+:8])+3*10'(dc)+10'd2;
                        default: ;
                    endcase
                end
                flat_dc[lane] <= is_angular ? angular_q[8*lane+:8] : dc_sum[9:2];
                planar_sum = 15'(horizontal_left)+15'(horizontal_right)+15'(vertical_bottom)+
                             15'(vertical_top[lane])+15'(side)+15'($signed(lane)*slope);
                prediction[lane] <= mode == 0 ? 8'(planar_sum >> (extent_log2+1'b1)) : flat_dc[lane];
                mixed = $signed({1'b0,prediction[lane]})+
                        $signed(pipe_residual[2][16*lane+:16]);
                pixel[8*lane+:8] <= mixed < 0 ? 8'd0 : mixed > 17'sd255 ? 8'd255 : mixed[7:0];
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            finish_pending <= 0;
            coded <= 0;
            big <= 0;
            origin_x <= 0;
            origin_y <= 0;
            extent_log2 <= 3'(MIN_LOG2);
            mode <= 0;
            x <= 0;
            y <= 0;
            residual_group <= 0;
        end else begin
            if (coeff_done) finish_pending <= 1;
            else if (transform_finish && finish_ready[big]) finish_pending <= 0;
            if (kick) begin
                origin_x <= tu_x;
                origin_y <= tu_y;
                extent_log2 <= tu_log2_size;
                mode <= tu_mode;
                big <= tu_log2_size == 3'(MAX_LOG2);
                coded <= tu_coded;
                x <= 0;
                y <= 0;
                residual_group <= 0;
                state <= EDGES;
            end else if (state == EDGES && edges_valid) begin
                top_q <= top_edge;
                left_q <= left_edge;
                state <= PREPARE;
            end else if (state == PREPARE && (!is_angular || angular_ready)) begin
                state <= RASTER;
            end else if (state == DRAIN && take_pixel && pixel_last) begin
                state <= IDLE;
            end else if (issue) begin
                residual_group <= last_group ? 0 : residual_group+1'b1;
                if (issue_last) state <= DRAIN;
                else if (!is_angular) begin
                    if (int'(x)+4 == int'(side)) begin
                        x <= 0;
                        y <= y+1'b1;
                    end else x <= x+5'd4;
                end
            end
        end
    end
endmodule
