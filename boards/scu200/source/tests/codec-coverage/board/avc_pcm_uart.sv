`timescale 1ns/1ps

module avc_pcm_uart (
    input logic av1_clk_p, av1_clk_n, av1_uart_rx,
    output logic av1_uart_tx
);
    wire ref_clk, clk;
    IBUFDS ref_buffer (.I(av1_clk_p), .IB(av1_clk_n), .O(ref_clk));
    BUFGCE_DIV #(.BUFGCE_DIVIDE(2)) clock_buffer (.I(ref_clk), .O(clk), .CE(1'b1), .CLR(1'b0));

    logic [7:0] reset_pipe = '1;
    always_ff @(posedge clk) reset_pipe <= {reset_pipe[6:0], 1'b0};
    wire reset = reset_pipe[7];

    logic tx_ready, rx_valid, busy, done, passed, reporting;
    logic [7:0] rx_data, tx_data;
    logic [3:0] report_index;
    logic [31:0] encoded_bytes, encoded_crc;
    wire tx_start = reporting && tx_ready;
    wire start = rx_valid && rx_data == "T" && !reporting && !busy && !done;

    uart_bytes #(.CLKS(868)) serial (
        .clk, .reset, .rx(av1_uart_rx), .tx(av1_uart_tx),
        .tx_start, .tx_data, .tx_ready, .rx_valid, .rx_data
    );
    avc_pcm_selftest test (.clk, .reset, .start, .busy, .done, .passed, .encoded_bytes, .encoded_crc);

    // Reply is ASCII AVC1, a one-byte pass flag, byte count and CRC32 (LE).
    always_comb begin
        case (report_index)
            0: tx_data = "A";
            1: tx_data = "V";
            2: tx_data = "C";
            3: tx_data = "1";
            4: tx_data = {7'd0, passed};
            5, 6, 7, 8: tx_data = encoded_bytes[8*(report_index - 5) +: 8];
            default: tx_data = encoded_crc[8*(report_index - 9) +: 8];
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            reporting <= 0;
            report_index <= 0;
        end else if (done) begin
            reporting <= 1;
            report_index <= 0;
        end else if (tx_start) begin
            if (report_index == 12) reporting <= 0;
            else report_index <= report_index + 1'b1;
        end
    end
endmodule
