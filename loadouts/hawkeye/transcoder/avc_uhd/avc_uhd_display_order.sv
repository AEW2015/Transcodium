// Order fenced decoded surfaces before the FPGA scaler consumes them.
// Payload carries the surface handle, decode identity and original timestamps.
module avc_uhd_display_order #(
    parameter int WINDOW_BITS = 3,
    parameter int PAYLOAD_BITS = 164
) (
    input  logic                    clk, reset,
    input  logic                    start_valid,
    output logic                    start_ready,
    input  logic [31:0]             start_index,
    input  logic                    in_valid,
    output logic                    in_ready,
    input  logic [31:0]             in_index,
    input  logic [PAYLOAD_BITS-1:0]  in_payload,
    output logic                    rejected,
    output logic                    out_valid,
    input  logic                    out_ready,
    output logic [31:0]             out_index,
    output logic [PAYLOAD_BITS-1:0]  out_payload
);
    localparam int WINDOW = 1 << WINDOW_BITS;

    logic [31:0] next_index;
    logic [WINDOW-1:0] occupied;
    logic [PAYLOAD_BITS-1:0] payload [WINDOW];

    wire [WINDOW_BITS-1:0] in_slot = in_index[WINDOW_BITS-1:0];
    wire [WINDOW_BITS-1:0] out_slot = next_index[WINDOW_BITS-1:0];
    wire stale = in_index < next_index;
    wire in_window = !stale && in_index - next_index < 32'(WINDOW);
    wire accepted = in_valid && in_ready;

    assign start_ready = !reset && occupied == '0;
    assign in_ready = !reset && !start_valid && (stale || in_window);
    assign out_valid = !reset && occupied[out_slot];
    assign out_index = next_index;
    assign out_payload = payload[out_slot];

    always_ff @(posedge clk) begin
        if (reset) begin
            next_index <= 0;
            occupied <= '0;
            rejected <= 0;
        end else begin
            rejected <= accepted && (stale || occupied[in_slot]);
            if (start_valid && start_ready)
                next_index <= start_index;
            if (out_valid && out_ready) begin
                occupied[out_slot] <= 0;
                next_index <= next_index + 1'b1;
            end
            if (accepted && !stale && !occupied[in_slot]) begin
                occupied[in_slot] <= 1;
                payload[in_slot] <= in_payload;
            end
        end
    end
endmodule
