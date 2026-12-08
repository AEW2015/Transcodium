// H.264 signed motion-vector differences, horizontal then vertical.
// Neighbor inputs are the sums of absolute same-list MVDs for A and B.
module avc_cabac_mvd (
    input logic clk, rst,
    input logic in_valid,
    output logic in_ready,
    input logic [7:0] neighbor_x_sum, neighbor_y_sum,

    output logic bin_req_valid,
    input logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input logic bin_rsp_value, bin_rsp_error,

    output logic out_valid,
    input logic out_ready,
    output logic signed [15:0] mvd_x, mvd_y,
    output logic out_error
);
    typedef enum logic [1:0] {IDLE, REQUEST, RESPONSE, OUTPUT} phase_t;
    typedef enum logic [2:0] {LEADING, UNARY, ESCAPE_PREFIX, ESCAPE_SUFFIX, SIGN_BIT} bin_t;
    phase_t phase;
    bin_t bin_kind;

    logic vertical;
    logic [7:0] saved_x_sum, saved_y_sum, selected_sum;
    logic [8:0] context_base, leading_context, unary_context;
    logic [16:0] magnitude, prefix_increment, suffix_increment;
    logic [4:0] order, suffix_left;

    assign in_ready = !rst && phase == IDLE;
    assign bin_req_valid = !rst && phase == REQUEST;
    assign bin_rsp_ready = !rst && phase == RESPONSE;
    assign out_valid = !rst && phase == OUTPUT;
    assign context_base = vertical ? 9'd47 : 9'd40;
    assign selected_sum = vertical ? saved_y_sum : saved_x_sum;
    assign leading_context = context_base + 9'(selected_sum > 2) + 9'(selected_sum > 32);
    assign unary_context = context_base + (magnitude < 4 ? 9'd2 + 9'(magnitude) : 9'd6);
    assign bin_req_mode = (bin_kind == LEADING || bin_kind == UNARY) ? 2'd0 : 2'd1;
    assign bin_req_context = bin_kind == LEADING ? leading_context : bin_kind == UNARY ? unary_context : 9'd0;
    assign prefix_increment = 17'd1 << order;
    assign suffix_increment = bin_rsp_value ? (17'd1 << (suffix_left - 1'b1)) : 17'd0;

    task automatic finish_axis(input logic signed [15:0] value);
        if (vertical) begin
            mvd_y <= value;
            phase <= OUTPUT;
        end else begin
            mvd_x <= value;
            vertical <= 1;
            magnitude <= 0;
            bin_kind <= LEADING;
            phase <= REQUEST;
        end
    endtask

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
        end else case (phase)
            IDLE: if (in_valid) begin
                saved_x_sum <= neighbor_x_sum;
                saved_y_sum <= neighbor_y_sum;
                vertical <= 0;
                magnitude <= 0;
                mvd_x <= 0;
                mvd_y <= 0;
                out_error <= 0;
                bin_kind <= LEADING;
                phase <= REQUEST;
            end
            REQUEST: if (bin_req_ready) phase <= RESPONSE;
            RESPONSE: if (bin_rsp_valid) begin
                phase <= REQUEST;
                if (bin_rsp_error) begin
                    out_error <= 1;
                    phase <= OUTPUT;
                end else case (bin_kind)
                    LEADING: if (bin_rsp_value) begin
                        magnitude <= 1;
                        bin_kind <= UNARY;
                    end else finish_axis(0);
                    UNARY: if (bin_rsp_value) begin
                        magnitude <= magnitude + 1'b1;
                        if (magnitude == 8) begin
                            order <= 3;
                            bin_kind <= ESCAPE_PREFIX;
                        end
                    end else bin_kind <= SIGN_BIT;
                    ESCAPE_PREFIX: if (bin_rsp_value) begin
                        if (magnitude + prefix_increment > 17'd32768) begin
                            out_error <= 1;
                            phase <= OUTPUT;
                        end else begin
                            magnitude <= magnitude + prefix_increment;
                            order <= order + 1'b1;
                        end
                    end else begin
                        suffix_left <= order;
                        bin_kind <= ESCAPE_SUFFIX;
                    end
                    ESCAPE_SUFFIX: begin
                        magnitude <= magnitude + suffix_increment;
                        suffix_left <= suffix_left - 1'b1;
                        if (suffix_left == 1) bin_kind <= SIGN_BIT;
                    end
                    SIGN_BIT: begin
                        if (magnitude > 17'd32768 || (magnitude == 17'd32768 && !bin_rsp_value)) begin
                            out_error <= 1;
                            phase <= OUTPUT;
                        end else finish_axis(bin_rsp_value ? -$signed(magnitude[15:0]) : $signed(magnitude[15:0]));
                    end
                    default: begin
                        out_error <= 1;
                        phase <= OUTPUT;
                    end
                endcase
            end
            OUTPUT: if (out_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
