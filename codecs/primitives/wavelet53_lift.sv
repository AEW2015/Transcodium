// Reversible 5/3 lifting for zero-origin lines with symmetric extension.
// Forward input is even/odd samples and output is low/high coefficients.
// Inverse input is low/high coefficients and output is even/odd samples.
module wavelet53_lift #(
    parameter int SAMPLE_BITS = 10,
    parameter int INVERSE = 0,
    localparam int WORD_BITS = SAMPLE_BITS + 2
) (
    input  logic                        clk, rst,
    input  logic                        start_valid,
    output logic                        start_ready,
    input  logic [15:0]                 line_samples,
    input  logic                        pair_valid,
    output logic                        pair_ready,
    input  logic signed [WORD_BITS-1:0] in_even, in_odd,
    output logic                        out_valid,
    input  logic                        out_ready,
    output logic signed [WORD_BITS-1:0] out_even, out_odd,
    output logic                        out_has_odd, out_last
);
    typedef logic signed [WORD_BITS-1:0] word_t;
    typedef enum logic [1:0] {IDLE, INPUT_PAIRS, TAIL, DRAIN} state_t;
    state_t state;
    logic [15:0] remaining;
    logic have_pending, pending_odd, available, in_has_odd;
    word_t pending_even, pending_second;
    word_t next_even, following_even, following_odd, tail_even, tail_odd;

    function automatic word_t average(input word_t left, input word_t right);
        logic signed [WORD_BITS:0] sum;
        sum = $signed(left) + $signed(right);
        average = WORD_BITS'(sum >>> 1);
    endfunction

    function automatic word_t update(input word_t left, input word_t right);
        logic signed [WORD_BITS+1:0] sum;
        sum = $signed((WORD_BITS+2)'(left)) + $signed((WORD_BITS+2)'(right)) + $signed((WORD_BITS+2)'(2));
        update = WORD_BITS'(sum >>> 2);
    endfunction

    assign available = !out_valid || out_ready;
    assign start_ready = !rst && state == IDLE && line_samples != 0;
    assign pair_ready = !rst && state == INPUT_PAIRS && available;
    assign in_has_odd = remaining > 1;

    if (INVERSE == 0) begin : analysis_lift
        word_t end_detail, previous_detail, next_detail;
        logic pending_is_first;
        assign next_even = in_even;
        assign next_detail = pending_second - average(pending_even, in_even);
        assign following_even = pending_even + update(pending_is_first ? next_detail : previous_detail, next_detail);
        assign following_odd = next_detail;
        assign end_detail = pending_odd ? pending_second - pending_even : previous_detail;
        assign tail_even = pending_is_first && !pending_odd ? pending_even :
                           pending_even + update(pending_is_first ? end_detail : previous_detail, end_detail);
        assign tail_odd = end_detail;
        always_ff @(posedge clk) begin
            if (rst || (start_valid && start_ready)) begin
                pending_is_first <= 1;
                previous_detail <= 0;
            end else if (pair_valid && pair_ready && have_pending) begin
                pending_is_first <= 0;
                previous_detail <= next_detail;
            end
        end
    end else begin : synthesis_lift
        word_t left_detail, right_detail;
        assign left_detail = have_pending ? pending_second : in_has_odd ? in_odd : '0;
        assign right_detail = in_has_odd ? in_odd : left_detail;
        assign next_even = in_even - update(left_detail, right_detail);
        assign following_even = pending_even;
        assign following_odd = pending_second + average(pending_even, next_even);
        assign tail_even = pending_even;
        assign tail_odd = pending_second + pending_even;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            out_valid <= 0;
            out_last <= 0;
            out_has_odd <= 0;
            have_pending <= 0;
            pending_odd <= 0;
            remaining <= 0;
            pending_even <= 0;
            pending_second <= 0;
            out_even <= 0;
            out_odd <= 0;
        end else begin
            if (out_valid && out_ready) out_valid <= 0;
            case (state)
                IDLE: if (start_valid && start_ready) begin
                    remaining <= line_samples;
                    have_pending <= 0;
                    state <= INPUT_PAIRS;
                end
                INPUT_PAIRS: if (pair_valid && pair_ready) begin
                    if (have_pending) begin
                        out_even <= following_even;
                        out_odd <= following_odd;
                        out_has_odd <= 1;
                        out_last <= 0;
                        out_valid <= 1;
                    end
                    pending_even <= next_even;
                    pending_second <= in_has_odd ? in_odd : '0;
                    pending_odd <= in_has_odd;
                    have_pending <= 1;
                    if (remaining <= 2) begin
                        remaining <= 0;
                        state <= TAIL;
                    end else begin
                        remaining <= remaining - 16'd2;
                    end
                end
                TAIL: if (available) begin
                    out_even <= tail_even;
                    out_odd <= pending_odd ? tail_odd : '0;
                    out_has_odd <= pending_odd;
                    out_last <= 1;
                    out_valid <= 1;
                    state <= DRAIN;
                end
                DRAIN: if (out_valid && out_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
