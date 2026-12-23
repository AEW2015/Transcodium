`timescale 1ns/1ps
// One frame-owned pilot spill. Direct delivery retains the original DMA
// cycle when the packet writer can accept. The first blocked word enters
// the spill, which then owns all further words until generation clear.
module pilot_spool (
    input logic clk, clear, enable,
    input logic in_valid,
    input logic [72:0] in_data,
    output logic in_ready,
    output logic out_valid,
    output logic [72:0] out_data,
    input logic out_ready,
    output logic overflow
);
    typedef enum logic [1:0] {WR_IDLE, WR_LOW, WR_HIGH} wr_state_t;
    typedef enum logic [1:0] {RD_IDLE, RD_GET_LOW, RD_HIGH, RD_GET_HIGH} rd_state_t;
    wr_state_t wr_state;
    rd_state_t rd_state;
    logic spilled, frame_q, terminal_valid, prefetched_valid;
    logic [2:0] terminal_size;
    logic [12:0] terminal_index;
    logic [13:0] written, read_words;
    logic [63:0] wr_data, prefetched;
    logic [31:0] low_data, mem_out;

    wire direct_path = !spilled && out_ready;
    wire spill_ready = wr_state == WR_IDLE && written != 14'd8192 && !terminal_valid;
    // Retirement readiness is local. Once RUN is killed, the spill
    // discards any remaining FIFO words until generation clear.
    assign in_ready = direct_path || spill_ready;
    wire active = enable && !clear && !overflow;
    assign out_valid = active && (spilled ? prefetched_valid : in_valid && out_ready);
    wire out_terminal = terminal_valid && read_words[12:0] == terminal_index;
    assign out_data = spilled ?
        {out_terminal, out_terminal ? terminal_size : 3'd7, frame_q, 4'd0, prefetched} : in_data;

    wire capture = active && in_valid && spill_ready && !direct_path;
    wire dequeue = spilled && out_ready && out_valid;
    wire writing = !clear && wr_state != WR_IDLE;
    wire read_low = enable && !clear && !writing && rd_state == RD_IDLE &&
                    !prefetched_valid && read_words != written;
    wire read_high = enable && !clear && !writing && rd_state == RD_HIGH;
    wire [13:0] address = writing ? {written[12:0], wr_state == WR_HIGH} :
                                     {read_words[12:0], read_high};
    wire [31:0] mem_in = wr_state == WR_HIGH ? wr_data[63:32] : wr_data[31:0];

    // Only the local staging state enables this payload register.
    always_ff @(posedge clk)
        if (wr_state == WR_IDLE) wr_data <= in_data[63:0];

    SP512K #(.OUTREG("NO_REG"), .GSR("DISABLED"), .ECC_BYTE_SEL("BYTE_EN")) storage (
        .CLK(clk), .AD(address), .CS(1'b1), .CE(writing || read_low || read_high),
        .WE(writing), .DI(mem_in), .DO(mem_out), .BYTEEN_N(4'b0),
        .RSTOUT(1'b0), .CEOUT(1'b1), .ERRDECA(), .ERRDECB()
    );

    always_ff @(posedge clk) begin
        if (clear) begin
            spilled <= 0;
            frame_q <= 0;
            terminal_valid <= 0;
            terminal_size <= 0;
            terminal_index <= 0;
            overflow <= 0;
            wr_state <= WR_IDLE;
            written <= 0;
        end else begin
            if (capture) begin
                if (!spilled) frame_q <= in_data[68];
                else if (frame_q != in_data[68]) overflow <= 1;
                spilled <= 1;
                if (in_data[72]) begin
                    terminal_valid <= 1;
                    terminal_size <= in_data[71:69];
                    terminal_index <= written[12:0];
                end
            end
            if (enable && spilled && in_valid && (terminal_valid || written == 14'd8192))
                overflow <= 1;
            case (wr_state)
                WR_IDLE: if (capture) wr_state <= WR_LOW;
                WR_LOW: wr_state <= WR_HIGH;
                WR_HIGH: begin
                    wr_state <= WR_IDLE;
                    written <= written + 1'b1;
                end
                default: wr_state <= WR_IDLE;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (clear) begin
            rd_state <= RD_IDLE;
            read_words <= 0;
            prefetched_valid <= 0;
        end else begin
            if (dequeue) begin
                prefetched_valid <= 0;
                read_words <= read_words + 1'b1;
            end
            case (rd_state)
                RD_IDLE: if (read_low) rd_state <= RD_GET_LOW;
                RD_GET_LOW: begin
                    low_data <= mem_out;
                    rd_state <= RD_HIGH;
                end
                RD_HIGH: if (read_high) rd_state <= RD_GET_HIGH;
                RD_GET_HIGH: begin
                    prefetched <= {mem_out, low_data};
                    prefetched_valid <= 1;
                    rd_state <= RD_IDLE;
                end
                default: rd_state <= RD_IDLE;
            endcase
        end
    end
endmodule
