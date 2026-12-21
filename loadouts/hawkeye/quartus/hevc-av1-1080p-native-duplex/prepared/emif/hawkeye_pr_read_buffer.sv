// Single-clock elastic stage for all AXI R fields crossing the PR partition.
// Neither direction of the interface has a combinational ready/valid path.
module hawkeye_pr_read_buffer #(
    parameter int WIDTH = 266,
    parameter bit PARITY_STORAGE = 1'b0,
    parameter bit PREFILL_FREE_SLOT = 1'b0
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
    logic read_bank, write_bank;
    logic [WIDTH-1:0] head, spare;
    wire push = input_valid && input_ready;
    wire pop = output_valid && output_ready;

    assign empty = occupied == 0;
    assign input_ready = reset_n && occupied < 2;
    assign output_valid = reset_n && !empty;
    assign output_payload = PARITY_STORAGE && read_bank ? spare : head;

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            occupied <= 0;
            read_bank <= 0;
            write_bank <= 0;
        end else begin
            if (PARITY_STORAGE) begin
                if (pop) read_bank <= ~read_bank;
                if (push) write_bank <= ~write_bank;
            end
            case ({push, pop})
                2'b10: occupied <= occupied + 1'b1;
                2'b01: occupied <= occupied - 1'b1;
                default: begin end
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (PARITY_STORAGE) begin
            // Consumer response decode can advance the read parity but never
            // gates a data-bank write. These registers don't copy on a pop.
            // In native command mode, sampling an unowned tail slot does
            // not admit a command. Only push transfers ownership. This
            // keeps calibrated/ready/reset out of the wide storage enable.
            if ((PREFILL_FREE_SLOT ? occupied < 2 : push) && !write_bank) head <= input_payload;
            if ((PREFILL_FREE_SLOT ? occupied < 2 : push) && write_bank) spare <= input_payload;
        end else begin
            if (push && (empty || pop))
                head <= input_payload;
            else if (pop && occupied == 2)
                head <= spare;
            if (push && !empty && !pop)
                spare <= input_payload;
        end
    end
endmodule
