// Progressive Intra_16x16 luma significance. Category 0 is the direct DC interface.
// The category 1 wrapper supplies the corresponding AC-neighbor block flags.
// The shared CABAC engine owns arithmetic state and context writeback.
module avc_cabac_i16_dc_map #(
    parameter int TAG_BITS = 32,
    parameter bit CATEGORY1_AC = 0
) (
    input  logic                    clk, rst,
    input  logic                    in_valid,
    output logic                    in_ready,
    input  logic [TAG_BITS-1:0]     in_tag,
    input  logic                    in_coded_known, in_coded,
    input  logic                    left_available, left_pcm, left_i16, left_dc_coded,
    input  logic                    top_available, top_pcm, top_i16, top_dc_coded,

    output logic                    bin_req_valid,
    input  logic                    bin_req_ready,
    output logic [8:0]              bin_req_context,
    input  logic                    bin_rsp_valid,
    output logic                    bin_rsp_ready,
    input  logic                    bin_rsp_value, bin_rsp_error,

    output logic                    out_valid,
    input  logic                    out_ready,
    output logic [TAG_BITS-1:0]     out_tag,
    output logic                    out_error, out_coded,
    output logic [15:0]             out_significant,
    output logic [3:0]              out_last,
    output logic [4:0]              out_nonzero
);
    typedef enum logic [1:0] {IDLE, REQUEST, RESPONSE, OUTPUT} state_t;
    typedef enum logic [1:0] {CODED, SIGNIFICANT, LAST} bin_kind_t;
    localparam logic [8:0] CODED_BASE = CATEGORY1_AC ? 9'd89 : 9'd85;
    localparam logic [8:0] SIGNIFICANT_BASE = CATEGORY1_AC ? 9'd120 : 9'd105;
    localparam logic [8:0] LAST_BASE = CATEGORY1_AC ? 9'd181 : 9'd166;
    localparam logic [3:0] INFERRED_POSITION = CATEGORY1_AC ? 4'd14 : 4'd15;

    state_t state;
    bin_kind_t bin_kind;
    logic [3:0] position;
    logic [1:0] coded_context_increment;

    assign in_ready = !rst && state == IDLE;
    assign bin_req_valid = !rst && state == REQUEST;
    assign bin_rsp_ready = !rst && state == RESPONSE;
    assign out_valid = !rst && state == OUTPUT;

    // The current macroblock is intra. An unavailable neighbor contributes 1.
    wire left_condition = !left_available || left_pcm || (left_i16 && left_dc_coded);
    wire top_condition = !top_available || top_pcm || (top_i16 && top_dc_coded);

    always_comb begin
        case (bin_kind)
            CODED:       bin_req_context = CODED_BASE + 9'(coded_context_increment);
            SIGNIFICANT: bin_req_context = SIGNIFICANT_BASE + 9'(position);
            LAST:        bin_req_context = LAST_BASE + 9'(position);
            default:     bin_req_context = 0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            bin_kind <= CODED;
        end else begin
            case (state)
                IDLE: if (in_valid) begin
                    out_tag <= in_tag;
                    out_error <= 0;
                    out_coded <= in_coded_known && in_coded;
                    out_significant <= 0;
                    out_last <= 0;
                    out_nonzero <= 0;
                    position <= 0;
                    coded_context_increment <= {top_condition, left_condition};
                    bin_kind <= in_coded_known ? SIGNIFICANT : CODED;
                    state <= in_coded_known && !in_coded ? OUTPUT : REQUEST;
                end
                REQUEST: if (bin_req_ready) state <= RESPONSE;
                RESPONSE: if (bin_rsp_valid) begin
                    if (bin_rsp_error) begin
                        out_error <= 1;
                        out_coded <= 0;
                        out_significant <= 0;
                        out_last <= 0;
                        out_nonzero <= 0;
                        state <= OUTPUT;
                    end else if (bin_kind == CODED) begin
                        out_coded <= bin_rsp_value;
                        bin_kind <= SIGNIFICANT;
                        state <= bin_rsp_value ? REQUEST : OUTPUT;
                    end else if (bin_kind == SIGNIFICANT && bin_rsp_value) begin
                        out_significant[position] <= 1;
                        out_nonzero <= out_nonzero + 1'b1;
                        bin_kind <= LAST;
                        state <= REQUEST;
                    end else if (bin_kind == LAST && bin_rsp_value) begin
                        out_last <= position;
                        state <= OUTPUT;
                    end else if (position == INFERRED_POSITION - 1'b1) begin
                        // No signaled last. Both flags are inferred at the terminal position.
                        out_significant[INFERRED_POSITION] <= 1;
                        out_nonzero <= out_nonzero + 1'b1;
                        out_last <= INFERRED_POSITION;
                        state <= OUTPUT;
                    end else begin
                        position <= position + 1'b1;
                        bin_kind <= SIGNIFICANT;
                        state <= REQUEST;
                    end
                end
                OUTPUT: if (out_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
