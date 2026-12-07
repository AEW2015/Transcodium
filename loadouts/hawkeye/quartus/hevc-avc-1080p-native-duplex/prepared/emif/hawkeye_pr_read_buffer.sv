// Single-clock elastic stage for all AXI R fields crossing the PR partition.
// Neither direction of the interface has a combinational ready/valid path.
module hawkeye_pr_read_buffer #(
    parameter int WIDTH = 266
) (
    input logic clk,
    input logic reset_n,
    input logic input_valid,
    output logic input_ready,
    input logic [WIDTH-1:0] input_payload,
    output logic output_valid,
    input logic output_ready,
    output logic [WIDTH-1:0] output_payload,
    output logic empty
);
    logic [1:0] occupied;
    logic [WIDTH-1:0] head, spare;
    wire push = input_valid && input_ready;
    wire pop = output_valid && output_ready;

    assign empty = occupied == 0;
    assign input_ready = reset_n && occupied < 2;
    assign output_valid = reset_n && !empty;
    assign output_payload = head;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            occupied <= 0;
        end else begin
            case ({push, pop})
                2'b10: occupied <= occupied + 1'b1;
                2'b01: occupied <= occupied - 1'b1;
                default: begin end
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (push && (empty || pop))
            head <= input_payload;
        else if (pop && occupied == 2)
            head <= spare;
        if (push && !empty && !pop)
            spare <= input_payload;
    end
endmodule
