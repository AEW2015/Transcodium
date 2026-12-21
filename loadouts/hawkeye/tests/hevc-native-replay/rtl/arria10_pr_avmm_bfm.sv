`timescale 1ns/1ps

// Register-level model of the PR core's Avalon slave. Payload words are test data.
module arria10_pr_avmm_bfm (
    input  logic        clk,
    input  logic        isolated,
    input  logic        crc_error,
    input  logic        stuck_start,
    input  logic [31:0] first_word,
    input  logic [31:0] last_word,
    input  logic        pr_nreset,
    input  logic [3:0]  pr_address,
    input  logic        pr_read,
    input  logic        pr_write,
    input  logic [31:0] pr_writedata,
    output logic [31:0] pr_readdata,
    output logic        pr_waitrequest,
    output int          data_writes = 0,
    output int          start_writes = 0,
    output int          stalled_cycles = 0
);
    logic [2:0] status = 0;
    logic [1:0] finish_ticks = 0;
    logic [7:0] cycle = 0;
    logic [31:0] stalled_data = 0;
    logic [3:0] stalled_address = 0;
    logic stalled_write = 0;

    assign pr_waitrequest = cycle[1:0] == 2'b01;
    assign pr_readdata = {27'd0, status, 2'd0};

    always @(posedge clk) begin
        cycle <= cycle + 1'b1;
        if ((pr_read || pr_write) && !isolated)
            $fatal(1, "Avalon transfer attempted outside isolation");
        if (!pr_nreset) begin
            status <= 3'd0;
            finish_ticks <= '0;
            stalled_write <= 1'b0;
            data_writes <= 0;
        end else begin
            if (isolated && stalled_write &&
                (!pr_write || pr_address !== stalled_address || pr_writedata !== stalled_data))
                $fatal(1, "Avalon write changed while waiting");
            stalled_write <= pr_write && pr_waitrequest;
            stalled_data <= pr_writedata;
            stalled_address <= pr_address;
            if ((pr_read || pr_write) && pr_waitrequest)
                stalled_cycles <= stalled_cycles + 1;
            if (finish_ticks != 0) begin
                finish_ticks <= finish_ticks - 1'b1;
                if (finish_ticks == 1)
                    status <= crc_error ? 3'd2 : 3'd5;
            end
            if (pr_write && !pr_waitrequest) begin
                case (pr_address)
                    4'd1: begin
                        if (pr_writedata != 1 || status != 0)
                            $fatal(1, "invalid PR start write");
                        start_writes <= start_writes + 1;
                        status <= stuck_start ? 3'd0 : 3'd4;
                    end
                    4'd0: begin
                        if (status != 4 || data_writes > 1 || pr_writedata != (data_writes == 0 ? first_word : last_word))
                            $fatal(1, "invalid PR data write %h at index %0d", pr_writedata, data_writes);
                        data_writes <= data_writes + 1;
                        if (data_writes == 1)
                            finish_ticks <= 3;
                    end
                    default: $fatal(1, "invalid Avalon address");
                endcase
            end
        end
    end
endmodule
