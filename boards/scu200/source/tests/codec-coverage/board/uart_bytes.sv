module uart_bytes #(
    parameter int CLKS = 1736, C = $clog2(CLKS)
)(
    input logic clk, reset, rx, tx_start,
    input logic [7:0] tx_data,
    output logic tx, tx_ready, rx_valid,
    output logic [7:0] rx_data
);
    (* ASYNC_REG = "TRUE" *) logic [1:0] rx_sync = 2'b11;
    logic [C-1:0] r_count, t_count;
    logic [3:0] r_bit, t_left;
    logic receiving;
    logic [9:0] tx_shift;
    assign tx_ready = t_left == 0;
    assign tx = tx_ready ? 1'b1 : tx_shift[0];

    always_ff @(posedge clk) begin
        rx_sync <= {rx_sync[0],rx};
        rx_valid <= 0;
        if (reset) begin
            receiving <= 0;
            t_left <= 0;
        end else begin
            if (!receiving && !rx_sync[1]) begin
                receiving <= 1;
                r_bit <= 0;
                r_count <= C'(CLKS/2-1);
            end else if (receiving) begin
                if (r_count != 0) r_count <= r_count - 1'b1;
                else begin
                    r_count <= C'(CLKS-1);
                    r_bit <= r_bit + 1'b1;
                    if (r_bit == 0 && rx_sync[1]) receiving <= 0;
                    if (r_bit >= 1 && r_bit <= 8)
                        rx_data[3'(r_bit - 1'b1)] <= rx_sync[1];
                    if (r_bit == 9) begin
                        receiving <= 0;
                        rx_valid <= rx_sync[1];
                    end
                end
            end
            if (tx_ready && tx_start) begin
                tx_shift <= {1'b1,tx_data,1'b0};
                t_count <= C'(CLKS-1);
                t_left <= 10;
            end else if (!tx_ready) begin
                if (t_count != 0) t_count <= t_count - 1'b1;
                else begin
                    t_count <= C'(CLKS-1);
                    tx_shift <= {1'b1,tx_shift[9:1]};
                    t_left <= t_left - 1'b1;
                end
            end
        end
    end
endmodule
