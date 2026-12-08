`timescale 1ns/1ps

module p8_pixel_queue_tb;
    logic memory_clk = 0, clk = 0;
    logic memory_rst = 1, codec_rst = 1;
    always #2.5 memory_clk = !memory_clk;
    always #4 clk = !clk;

    logic feed = 0, consume = 0, close_frame = 0;
    int token_count = 0, trial = 0;
    logic [1:0] write_pixel, write_ready, write_last, read_pixel;
    logic [31:0] write_value [2];
    logic [32:0] pixel_token [2], held_token [2];
    logic [1:0] held = 0, seen_last = 0;
    int sent [2], retired [2], stalls [2];
    int codec_cycles = 0, held_total = 0;
    wire pixel_ready = consume && codec_cycles % 11 < 7;

    p8_pixel_queue_direct direct_path (
        .memory_clk, .memory_rst, .clk, .codec_rst, .pixel_ready,
        .write_pixel(write_pixel[0]), .write_ready(write_ready[0]), .write_last(write_last[0]),
        .write_value(write_value[0]), .read_pixel(read_pixel[0]), .pixel_token(pixel_token[0])
    );
    p8_pixel_queue_buffered buffered_path (
        .memory_clk, .memory_rst, .clk, .codec_rst, .pixel_ready,
        .write_pixel(write_pixel[1]), .write_ready(write_ready[1]), .write_last(write_last[1]),
        .write_value(write_value[1]), .read_pixel(read_pixel[1]), .pixel_token(pixel_token[1])
    );

    function automatic logic [31:0] token(input int index);
        return 32'h35f899a3 ^ (32'(trial) * 32'h479b261d) ^ (32'(index) * 32'h123c5d79);
    endfunction

    for (genvar port = 0; port < 2; port++) begin : endpoints
        assign write_pixel[port] = feed && sent[port] < token_count;
        assign write_last[port] = close_frame && sent[port] == token_count - 1;
        assign write_value[port] = token(sent[port]);

        always @(posedge memory_clk) begin
            if (memory_rst) sent[port] <= 0;
            else if (write_pixel[port] && write_ready[port]) sent[port] <= sent[port] + 1;
        end

        always @(posedge clk) begin
            if (codec_rst) begin
                retired[port] <= 0;
                seen_last[port] <= 0;
                held[port] <= 0;
                stalls[port] <= 0;
            end else begin
                if (held[port] && (!read_pixel[port] || pixel_token[port] !== held_token[port]))
                    $fatal(1, "P8 pixel queue mutated a stalled token on port %0d", port);
                held[port] <= read_pixel[port] && !pixel_ready;
                held_token[port] <= pixel_token[port];
                if (read_pixel[port] && !pixel_ready) stalls[port] <= stalls[port] + 1;
                if (read_pixel[port] && pixel_ready) begin
                    if (retired[port] >= token_count || seen_last[port] ||
                        pixel_token[port] !== {close_frame && retired[port] == token_count - 1, token(retired[port])})
                        $fatal(1, "lost, repeated, reordered or mistagged P8 pixel on port %0d at token %0d", port, retired[port]);
                    seen_last[port] <= pixel_token[port][32];
                    retired[port] <= retired[port] + 1;
                end
            end
        end
    end

    always @(posedge clk) codec_cycles <= codec_cycles + 1;

    task automatic restart(input int next_count, input bit closed, input int index);
        @(negedge memory_clk);
        memory_rst = 1;
        codec_rst = 1;
        feed = 0;
        consume = 0;
        repeat (6) @(negedge clk);
        token_count = next_count;
        close_frame = closed;
        trial = index;
        @(negedge memory_clk);
        memory_rst = 0;
        @(negedge clk);
        codec_rst = 0;
        feed = 1;
    endtask

    task automatic fill_both;
        wait (sent[0] == 128 && sent[1] == 130);
        repeat (6) @(negedge memory_clk);
        if (sent[0] != 128 || sent[1] != 130 || write_ready != 0 || read_pixel != 2'b11)
            $fatal(1, "pixel FIFO credits did not backpressure the reader with exactly two extra tokens");
    endtask

    task automatic drain;
        @(negedge clk);
        consume = 1;
        wait (retired[0] == token_count && retired[1] == token_count);
        repeat (12) @(negedge clk);
        if (sent[0] != token_count || sent[1] != token_count || read_pixel != 0 || seen_last != {2{close_frame}})
            $fatal(1, "unexpected P8 terminal token or leftover FIFO data");
        held_total = held_total + stalls[0] + stalls[1];
    endtask

    initial begin
        restart(401, 1, 1);
        fill_both();
        drain();

        // An interrupted reader reports only the prefix it accepted without a last token.
        restart(73, 0, 2);
        wait (sent[0] == 73 && sent[1] == 73);
        repeat (6) @(negedge clk);
        drain();

        // Reset both domains while the async FIFOs and the elastic stage hold data.
        restart(200, 1, 3);
        fill_both();
        restart(95, 1, 4);
        drain();

        if (held_total < 10) $fatal(1, "P8 backpressure was not exercised");
        $display("P8_PIXEL_QUEUE_PASS closed=496 failed_prefix=73 direct_reset=128 buffered_reset=130 held=%0d", held_total);
        $finish;
    end

    initial begin
        #100000;
        $fatal(1, "P8 pixel queue directed comparison timed out");
    end
endmodule
