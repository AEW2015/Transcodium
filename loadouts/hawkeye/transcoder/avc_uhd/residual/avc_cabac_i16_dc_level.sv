// One nonzero progressive Intra_16x16 luma coefficient, DC or AC.
// Supply the counts from earlier levels in reverse scan order for this block.
module avc_cabac_i16_dc_level #(
    parameter int TAG_BITS = 32,
    parameter bit CATEGORY1_AC = 1'b0
) (
    input  logic                    clk, rst,
    input  logic                    in_valid,
    output logic                    in_ready,
    input  logic [TAG_BITS-1:0]     in_tag,
    input  logic [4:0]              in_eq1, in_gt1,

    output logic                    bin_req_valid,
    input  logic                    bin_req_ready,
    output logic [1:0]              bin_req_mode,
    output logic [8:0]              bin_req_context,
    input  logic                    bin_rsp_valid,
    output logic                    bin_rsp_ready,
    input  logic                    bin_rsp_value, bin_rsp_error,

    output logic                    out_valid,
    input  logic                    out_ready,
    output logic [TAG_BITS-1:0]     out_tag,
    output logic                    out_error,
    output logic signed [15:0]     out_level
);
    typedef enum logic [1:0] {IDLE, REQUEST, RESPONSE, OUTPUT} state_t;
    typedef enum logic [2:0] {FIRST, UNARY, ESCAPE_PREFIX, ESCAPE_SUFFIX, SIGN} bin_kind_t;
    localparam logic [1:0] DECISION = 0, BYPASS = 1;
    localparam logic [8:0] LEVEL_BASE = CATEGORY1_AC ? 9'd237 : 9'd227;
    localparam logic [5:0] PREVIOUS_MAX = CATEGORY1_AC ? 6'd14 : 6'd15;

    state_t state;
    bin_kind_t bin_kind;
    logic [8:0] first_context, continuation_context;
    logic [15:0] magnitude;
    logic [13:0] escape_bits;
    logic [3:0] escape_count;

    wire exceeded_count = ({1'b0, in_eq1} + {1'b0, in_gt1}) > PREVIOUS_MAX;
    wire [14:0] shifted_escape = {escape_bits, bin_rsp_value};

    assign in_ready = !rst && state == IDLE;
    assign bin_req_valid = !rst && state == REQUEST;
    assign bin_rsp_ready = !rst && state == RESPONSE;
    assign out_valid = !rst && state == OUTPUT;
    assign bin_req_mode = bin_kind inside {FIRST, UNARY} ? DECISION : BYPASS;
    assign bin_req_context = bin_kind == FIRST ? first_context : bin_kind == UNARY ? continuation_context : 9'd0;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            bin_kind <= FIRST;
        end else begin
            case (state)
                IDLE: if (in_valid) begin
                    out_tag <= in_tag;
                    out_error <= exceeded_count;
                    out_level <= 0;
                    first_context <= LEVEL_BASE + (in_gt1 != 0 ? 9'd0 : 9'd1 + (in_eq1 >= 3 ? 9'd3 : 9'(in_eq1)));
                    continuation_context <= LEVEL_BASE + 9'd5 + (in_gt1 >= 4 ? 9'd4 : 9'(in_gt1));
                    magnitude <= 1;
                    escape_count <= 0;
                    bin_kind <= FIRST;
                    state <= exceeded_count ? OUTPUT : REQUEST;
                end
                REQUEST: if (bin_req_ready) state <= RESPONSE;
                RESPONSE: if (bin_rsp_valid) begin
                    state <= REQUEST;
                    if (bin_rsp_error) begin
                        out_error <= 1;
                        state <= OUTPUT;
                    end else case (bin_kind)
                        FIRST: begin
                            if (bin_rsp_value) begin
                                magnitude <= 2;
                                bin_kind <= UNARY;
                            end else begin
                                bin_kind <= SIGN;
                            end
                        end
                        UNARY: begin
                            if (!bin_rsp_value) begin
                                bin_kind <= SIGN;
                            end else begin
                                magnitude <= magnitude + 1'b1;
                                if (magnitude == 14) bin_kind <= ESCAPE_PREFIX;
                            end
                        end
                        ESCAPE_PREFIX: begin
                            if (bin_rsp_value) begin
                                // The next prefix order cannot fit a signed 16-bit level.
                                if (escape_count == 14) begin
                                    out_error <= 1;
                                    state <= OUTPUT;
                                end else begin
                                    escape_count <= escape_count + 1'b1;
                                end
                            end else if (escape_count == 0) begin
                                bin_kind <= SIGN;
                            end else begin
                                escape_bits <= 1;
                                bin_kind <= ESCAPE_SUFFIX;
                            end
                        end
                        ESCAPE_SUFFIX: begin
                            escape_bits <= shifted_escape[13:0];
                            escape_count <= escape_count - 1'b1;
                            if (escape_count == 1) begin
                                magnitude <= 16'(shifted_escape) + 16'd14;
                                bin_kind <= SIGN;
                            end
                        end
                        SIGN: begin
                            if (magnitude > 16'd32768 || (magnitude == 16'd32768 && !bin_rsp_value))
                                out_error <= 1;
                            else
                                out_level <= bin_rsp_value ? -$signed(magnitude) : $signed(magnitude);
                            state <= OUTPUT;
                        end
                        default: begin
                            out_error <= 1;
                            state <= OUTPUT;
                        end
                    endcase
                end
                OUTPUT: if (out_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
