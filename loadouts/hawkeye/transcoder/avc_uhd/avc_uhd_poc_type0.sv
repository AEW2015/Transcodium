// H.264 section 8.2.1.1 for the Sony progressive frame profile. The caller
// sends one header per picture. This profile has no bottom delta or MMCO 5.
module avc_uhd_poc_type0 #(
    parameter int LSB_BITS = 5
) (
    input  logic                clk, reset,
    input  logic                in_valid,
    output logic                in_ready,
    input  logic                in_idr, in_reference,
    input  logic [LSB_BITS-1:0] in_lsb,
    output logic                out_valid,
    input  logic                out_ready,
    output logic signed [31:0]  out_poc,
    output logic                out_error
);
    localparam logic signed [31:0] MODULUS = 32'sd1 <<< LSB_BITS;
    localparam logic signed [LSB_BITS:0] HALF_MODULUS = (LSB_BITS+1)'(MODULUS / 2);
    logic initialized;
    logic [LSB_BITS-1:0] previous_lsb;
    logic signed [31:0] previous_msb, current_msb;

    wire signed [LSB_BITS:0] difference = $signed({1'b0, in_lsb}) - $signed({1'b0, previous_lsb});
    wire malformed = in_idr ? (!in_reference || in_lsb != 0) : !initialized;

    assign in_ready = !reset && (!out_valid || out_ready);

    always_comb begin
        current_msb = previous_msb;
        if (in_idr)
            current_msb = 0;
        else if (difference <= -HALF_MODULUS)
            current_msb = previous_msb + MODULUS;
        else if (difference > HALF_MODULUS)
            current_msb = previous_msb - MODULUS;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            initialized <= 0;
            previous_lsb <= 0;
            previous_msb <= 0;
            out_valid <= 0;
        end else if (in_ready) begin
            out_valid <= in_valid;
            if (in_valid) begin
                out_error <= malformed;
                out_poc <= malformed ? 0 : current_msb + $signed({{(32-LSB_BITS){1'b0}}, in_lsb});
                if (!malformed && in_reference) begin
                    initialized <= 1;
                    previous_lsb <= in_lsb;
                    previous_msb <= current_msb;
                end
            end
        end
    end
endmodule
