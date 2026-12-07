// SPDX-License-Identifier: 0BSD
// One word crosses at a time. The source holds it until the destination
// consumes its registered copy and returns the acknowledgement.
module avant_usb_mailbox #(parameter int WIDTH = 33) (
    input wire wclk, wrst, wvalid,
    output wire wready,
    input wire [WIDTH-1:0] wdata,
    input wire rclk, rrst, rready,
    output logic rvalid,
    output logic [WIDTH-1:0] rdata
);
    logic request, acknowledged;
    (* syn_preserve = 1 *) logic [WIDTH-1:0] held;
    (* syn_preserve = 1, async_reg = "true" *) logic [1:0] req_sync, ack_sync;

    assign wready = ack_sync[1] == request;
    always_ff @(posedge wclk or posedge wrst) begin
        if (wrst) begin
            request <= 0;
            ack_sync <= 0;
        end else begin
            ack_sync <= {ack_sync[0], acknowledged};
            if (wvalid && wready) request <= !request;
        end
    end
    always_ff @(posedge wclk) begin
        if (!wrst && wvalid && wready) held <= wdata;
    end

    always_ff @(posedge rclk or posedge rrst) begin
        if (rrst) begin
            req_sync <= 0;
            acknowledged <= 0;
            rvalid <= 0;
        end else begin
            req_sync <= {req_sync[0], request};
            if (!rvalid && req_sync[1] != acknowledged) rvalid <= 1;
            if (rvalid && rready) begin
                acknowledged <= req_sync[1];
                rvalid <= 0;
            end
        end
    end
    always_ff @(posedge rclk) begin
        if (!rrst && !rvalid && req_sync[1] != acknowledged) rdata <= held;
    end
endmodule

// The FT601 and system reset chains assert together and release independently
// on their own clocks. Only published Gray pointers cross into the opposite
// domain. Each data slot remains held until its read pointer returns.
module avant_usb_rx_fifo #(
    parameter int WIDTH = 36,
    parameter int DEPTH = 16,
    parameter bit REGISTER_OUTPUT = 0
) (
    input wire wclk, wrst, wvalid,
    output wire wready,
    input wire [WIDTH-1:0] wdata,
    input wire rclk, rrst, rready,
    output wire rvalid,
    output wire [WIDTH-1:0] rdata
);
    localparam int ADDR_BITS = $clog2(DEPTH);
    localparam logic [ADDR_BITS:0] FULL_MASK = {2'b11, {(ADDR_BITS-1){1'b0}}};

    (* ram_style = "distributed" *) logic [WIDTH-1:0] slots [0:DEPTH-1];
    logic [ADDR_BITS:0] write_pointer, read_pointer;
    (* syn_preserve = 1 *) logic [ADDR_BITS:0] write_gray, read_gray;
    (* syn_preserve = 1, async_reg = "true" *) logic [ADDR_BITS:0] read_gray_w1, read_gray_w2;
    (* syn_preserve = 1, async_reg = "true" *) logic [ADDR_BITS:0] write_gray_r1, write_gray_r2;
    logic full, empty;

    assign wready = !wrst && !full;
    wire [WIDTH-1:0] read_slot = slots[read_pointer[ADDR_BITS-1:0]];
    wire take_slot;
    if (REGISTER_OUTPUT) begin : registered_read
        (* syn_preserve = 1 *) logic [WIDTH-1:0] output_word;
        logic output_valid;
        wire replace_word = !output_valid || rready;

        // The RAM slot is released only after this local register captures
        // it. Refill on the same clock that the prior word is consumed.
        assign take_slot = !rrst && !empty && replace_word;
        assign rvalid = !rrst && output_valid;
        assign rdata = output_word;
        always_ff @(posedge rclk) begin
            if (take_slot) output_word <= read_slot;
        end
        always_ff @(posedge rclk or posedge rrst) begin
            if (rrst) output_valid <= 0;
            else if (replace_word) output_valid <= !empty;
        end
    end else begin : fallthrough_read
        assign rvalid = !rrst && !empty;
        assign rdata = read_slot;
        assign take_slot = rvalid && rready;
    end

    wire [ADDR_BITS:0] next_write = write_pointer + (ADDR_BITS+1)'(wvalid && wready);
    wire [ADDR_BITS:0] next_read = read_pointer + (ADDR_BITS+1)'(take_slot);
    wire [ADDR_BITS:0] next_write_gray = next_write ^ (next_write >> 1);
    wire [ADDR_BITS:0] next_read_gray = next_read ^ (next_read >> 1);

    always_ff @(posedge wclk) begin
        if (wvalid && wready)
            slots[write_pointer[ADDR_BITS-1:0]] <= wdata;
    end

    always_ff @(posedge wclk or posedge wrst) begin
        if (wrst) begin
            write_pointer <= '0;
            write_gray <= '0;
            read_gray_w1 <= '0;
            read_gray_w2 <= '0;
            full <= 0;
        end else begin
            read_gray_w1 <= read_gray;
            read_gray_w2 <= read_gray_w1;
            write_pointer <= next_write;
            write_gray <= next_write_gray;
            full <= next_write_gray == (read_gray_w2 ^ FULL_MASK);
        end
    end

    always_ff @(posedge rclk or posedge rrst) begin
        if (rrst) begin
            read_pointer <= '0;
            read_gray <= '0;
            write_gray_r1 <= '0;
            write_gray_r2 <= '0;
            empty <= 1;
        end else begin
            write_gray_r1 <= write_gray;
            write_gray_r2 <= write_gray_r1;
            read_pointer <= next_read;
            read_gray <= next_read_gray;
            empty <= next_read_gray == write_gray_r2;
        end
    end

`ifndef SYNTHESIS
    initial begin
        assert (DEPTH >= 2 && DEPTH == (1 << ADDR_BITS));
    end
`endif
endmodule
