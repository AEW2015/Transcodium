`timescale 1ns/1ps

// Main 8-bit angular intra interpolation. Edges have already been substituted
// and filtered. Byte 0 is the corner; subsequent bytes walk away from it.
module hevc_angular4 #(parameter bit PIPELINED = 0) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [5:0] mode,
    input logic [2:0] log2_size,
    input logic chroma,
    input logic [519:0] top_edge, left_edge,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [4:0] pixel_x, pixel_y,
    output logic [31:0] pixel,
    output logic pixel_last
);
    localparam logic signed [6:0] ANGLE [0:32] = '{
        32,26,21,17,13,9,5,2,0,-2,-5,-9,-13,-17,-21,-26,-32,
        -26,-21,-17,-13,-9,-5,-2,0,2,5,9,13,17,21,26,32
    };

    function automatic int inverse_angle(input logic signed [6:0] angle);
        case (angle)
            -2: return 4096;
            -5: return 1638;
            -9: return 910;
            -13: return 630;
            -17: return 482;
            -21: return 390;
            -26: return 315;
            default: return 256;
        endcase
    endfunction

    function automatic logic [7:0] clip_pixel(input int value);
        if (value < 0) return 0;
        if (value > 255) return 255;
        return 8'(value);
    endfunction

    typedef enum logic [2:0] {IDLE, PREPARE, BUILD, BUILD_DRAIN, RASTER, DRAIN} state_t;
    state_t state;
    logic [519:0] main_edge, side_edge;
    logic signed [6:0] angle_q;
    logic [7:0] reference [-32:64];
    logic [5:0] size;
    logic [4:0] x, y;
    logic vertical, axis_boundary;
    int signed build_index, extension_start, side_index;
    logic signed [7:0] reference_index_q;
    logic [6:0] edge_index_q;
    logic side_q, reference_valid_q;

    logic signed [11:0] delta_x, delta_y;
    logic advance, output_empty;
    wire issue_last = {1'b0,x}+6'd4 == size && {1'b0,y}+6'd1 == size;

    assign start_ready = !reset && state == IDLE;
    assign extension_start = (int'(size) * int'(angle_q)) >>> 5;
    assign side_index = ((-build_index * inverse_angle(angle_q)) + 128) >>> 8;

    if (!PIPELINED) begin : serial_pixels
        assign advance = pixel_ready;
        assign output_empty = 1;
        assign pixel_valid = !reset && state == RASTER;
        assign pixel_x = x;
        assign pixel_y = y;
        assign pixel_last = state == RASTER && issue_last;
        always_comb begin
            pixel = 0;
            if (state == RASTER) begin
                for (int lane=0; lane<4; lane++) begin
                    int column, delta, fraction, index, filtered;
                    column = int'(x) + lane;
                    delta = (1 + (vertical ? int'(y) : column)) * int'(angle_q);
                    fraction = delta & 31;
                    index = (vertical ? column : int'(y)) + 1 + (delta >>> 5);
                    if (axis_boundary && (vertical ? column == 0 : y == 0)) begin
                        filtered = int'(main_edge[8+:8]) +
                            ((int'(side_edge[8*(1+(vertical ? int'(y) : column))+:8]) - int'(side_edge[0+:8])) >>> 1);
                        pixel[lane*8+:8] = clip_pixel(filtered);
                    end else if (fraction == 0) begin
                        pixel[lane*8+:8] = reference[index];
                    end else begin
                        filtered = (32-fraction)*int'(reference[index]) + fraction*int'(reference[index+1]) + 16;
                        pixel[lane*8+:8] = 8'(filtered >>> 5);
                    end
                end
            end
        end

    end else begin : pipelined_pixels
        logic [3:0] valid, last;
        logic [4:0] x_pipe [0:3], y_pipe [0:3];
        logic signed [7:0] addresses [0:3];
        logic [5:0] side_addresses [0:3];
        logic [3:0] edge_q, edge_sample;
        logic [4:0] fraction [0:3], fraction_q [0:3];
        logic [7:0] a [0:3], b [0:3], a_q [0:3];
        logic signed [14:0] products [0:3];

        assign advance = !valid[3] || pixel_ready;
        assign output_empty = !(|valid);
        assign pixel_valid = valid[3] && !reset;
        assign pixel_last = last[3];
        assign pixel_x = x_pipe[3];
        assign pixel_y = y_pipe[3];

        always_ff @(posedge clk) begin
            if (reset) valid <= '0;
            else if (advance) begin
                valid <= {valid[2:0],state == RASTER};
                last <= {last[2:0],issue_last};
                x_pipe[0] <= x;
                y_pipe[0] <= y;
                for (int i=1; i<4; i++) begin
                    x_pipe[i] <= x_pipe[i-1];
                    y_pipe[i] <= y_pipe[i-1];
                end
                for (int lane=0; lane<4; lane++) begin
                    logic [5:0] column, across, along;
                    logic signed [11:0] delta;
                    logic signed [8:0] corrected;
                    logic signed [14:0] rounded;
                    column = {1'b0,x}+6'(lane);
                    delta = vertical ? delta_y : delta_x+12'($signed(lane)*angle_q);
                    along = vertical ? column : {1'b0,y};
                    across = vertical ? {1'b0,y} : column;
                    addresses[lane] <= $signed({2'b00,along})+8'sd1+8'(delta >>> 5);
                    fraction[lane] <= delta[4:0];
                    side_addresses[lane] <= across+6'd1;
                    edge_q[lane] <= axis_boundary && along == 0;
                    edge_sample[lane] <= edge_q[lane];
                    a[lane] <= edge_q[lane] ? side_edge[8*side_addresses[lane]+:8] : reference[addresses[lane]];
                    b[lane] <= reference[addresses[lane]+8'sd1];
                    fraction_q[lane] <= fraction[lane];
                    corrected = $signed({1'b0,main_edge[8+:8]})+
                                (($signed({1'b0,a[lane]})-$signed({1'b0,side_edge[0+:8]})) >>> 1);
                    a_q[lane] <= a[lane];
                    products[lane] <= edge_sample[lane] ? 15'(clip_pixel(int'(corrected))) :
                        fraction_q[lane] == 0 ? 15'sd0 :
                        $signed({1'b0,fraction_q[lane]})*($signed({1'b0,b[lane]})-$signed({1'b0,a[lane]}));
                    rounded = products[lane]+$signed({2'b00,a_q[lane],5'b0})+15'sd16;
                    pixel[8*lane+:8] <= axis_boundary &&
                        (vertical ? int'(x_pipe[2])+lane == 0 : y_pipe[2] == 0) ?
                        products[lane][7:0] : rounded[12:5];
                end
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            reference_valid_q <= 0;
        end else begin
            reference_valid_q <= state == BUILD;
            if (reference_valid_q)
                reference[reference_index_q] <= side_q ?
                    side_edge[8*edge_index_q+:8] : main_edge[8*edge_index_q+:8];
            case (state)
                IDLE: if (start_valid) begin
                    size <= 6'd1 << log2_size;
                    vertical <= mode >= 18;
                    main_edge <= mode >= 18 ? top_edge : left_edge;
                    side_edge <= mode >= 18 ? left_edge : top_edge;
                    angle_q <= ANGLE[mode-2];
                    axis_boundary <= !chroma && log2_size < 5 && (mode == 10 || mode == 26);
                    x <= 0;
                    y <= 0;
                    state <= PREPARE;
                end
                PREPARE: begin
                    build_index <= extension_start < 0 ? extension_start : 0;
                    delta_x <= 12'(angle_q);
                    delta_y <= 12'(angle_q);
                    state <= BUILD;
                end
                BUILD: begin
                    reference_index_q <= 8'(build_index);
                    side_q <= build_index < 0;
                    edge_index_q <= build_index < 0 ? 7'(side_index) : 7'(build_index);
                    if (build_index == 2*int'(size)) state <= BUILD_DRAIN;
                    else build_index <= build_index + 1;
                end
                BUILD_DRAIN: state <= RASTER;
                RASTER: if (advance) begin
                    if (issue_last) state <= PIPELINED ? DRAIN : IDLE;
                    else if ({1'b0,x} + 6'd4 == size) begin
                        x <= 0;
                        y <= y + 1'b1;
                        delta_x <= 12'(angle_q);
                        delta_y <= delta_y+12'(angle_q);
                    end else begin
                        x <= x + 5'd4;
                        delta_x <= delta_x+(12'(angle_q) <<< 2);
                    end
                end
                DRAIN: if (output_empty) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
