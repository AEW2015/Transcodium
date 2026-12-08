// Synchronous storage decouples a camera chroma engine from the range writer.
module av1_camera_symbol_fifo #(
    parameter int CAPACITY = 512,
    localparam int ADDR_BITS = $clog2(CAPACITY < 2 ? 2 : CAPACITY)
) (
    input logic clk, rst,
    input logic in_valid,
    output logic in_ready,
    input logic [15:0] in_symbol,
    output logic out_valid,
    input logic out_ready,
    output logic [15:0] out_symbol,
    output logic empty
);
    logic [15:0] fifo [0:CAPACITY-1];
    logic [ADDR_BITS-1:0] write_addr, read_addr;
    logic [ADDR_BITS:0] stored;
    logic push, fetch;

    if (CAPACITY < 2 || (CAPACITY & (CAPACITY - 1)) != 0) begin : invalid_capacity
        initial $fatal(1, "Chroma FIFO capacity must be a power of two");
    end

    assign in_ready = !rst && stored != (ADDR_BITS+1)'(CAPACITY);
    assign push = in_valid && in_ready;
    assign fetch = !rst && stored != 0 && (!out_valid || out_ready);
    assign empty = stored == 0 && !out_valid;

    always_ff @(posedge clk) begin
        if (push) fifo[write_addr] <= in_symbol;
        if (fetch) out_symbol <= fifo[read_addr];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            write_addr <= '0;
            read_addr <= '0;
            stored <= '0;
            out_valid <= 1'b0;
        end else begin
            if (push) write_addr <= write_addr + 1'b1;
            if (fetch) begin
                read_addr <= read_addr + 1'b1;
                out_valid <= 1'b1;
            end else if (out_ready) begin
                out_valid <= 1'b0;
            end
            case ({push, fetch})
                2'b10: stored <= stored + 1'b1;
                2'b01: stored <= stored - 1'b1;
                default: begin end
            endcase
        end
    end
endmodule
