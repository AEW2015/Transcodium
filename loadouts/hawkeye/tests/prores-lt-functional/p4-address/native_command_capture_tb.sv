`timescale 1ns/1ps
module native_command_capture_tb;
    localparam int WIDTH = 321;
    logic clk = 0, reset_n = 0, input_valid = 0, output_ready = 0;
    logic [WIDTH-1:0] input_payload = '0;
    wire control_ready, control_valid, control_empty, candidate_ready, candidate_valid, candidate_empty;
    wire [WIDTH-1:0] control_payload, candidate_payload;
    logic [WIDTH-1:0] queued[$];
    int cycles = 0, pushes = 0, pops = 0, flushed = 0, flushes = 0;
    int simultaneous = 0, upstream_stalls = 0, downstream_stalls = 0;
    bit blocked = 0;
    logic [31:0] random_word = 32'h63a5ec09;

    always #2.5 clk = !clk;
    hawkeye_pr_read_buffer_control #(.WIDTH(WIDTH)) control (
        .clk, .reset_n, .input_valid, .input_ready(control_ready), .input_payload, .output_valid(control_valid),
        .output_ready, .output_payload(control_payload), .empty(control_empty)
    );
    hawkeye_pr_read_buffer #(.WIDTH(WIDTH), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1)) candidate (
        .clk, .reset_n, .input_valid, .input_ready(candidate_ready), .input_payload, .output_valid(candidate_valid),
        .output_ready, .output_payload(candidate_payload), .empty(candidate_empty)
    );

    always @(posedge clk or negedge reset_n) begin : scoreboard
        if (!reset_n) begin
            if (queued.size() != 0) begin
                flushed += queued.size();
                flushes++;
            end
            queued.delete();
            blocked = 0;
        end else begin
            cycles++;
            if ({control_ready, control_valid, control_empty} !== {candidate_ready, candidate_valid, candidate_empty})
                $fatal(1, "flow control differs at cycle %0d", cycles);
            if (control_ready !== (queued.size() < 2) || control_valid !== (queued.size() != 0))
                $fatal(1, "flow control disagrees at cycle %0d queue=%0d ready=%b valid=%b pushes=%0d pops=%0d",
                       cycles, queued.size(), control_ready, control_valid, pushes, pops);
            if (control_valid && (control_payload !== queued[0] || candidate_payload !== queued[0]))
                $fatal(1, "visible command changed or reordered at cycle %0d", cycles);
            if (control_valid && output_ready && input_valid && control_ready) simultaneous++;
            if (control_valid && !output_ready) downstream_stalls++;
            if (input_valid && !control_ready) upstream_stalls++;
            if (control_valid && output_ready) begin
                queued.delete(0);
                pops++;
            end
            if (input_valid && control_ready) begin
                queued.push_back(input_payload);
                pushes++;
            end
            blocked = input_valid && !control_ready;
        end
    end

    initial begin
        repeat (3) @(negedge clk);
        for (int index = 0; index < 4096; index++) begin
            reset_n = index % 173 != 0;
            random_word = {random_word[30:0], random_word[31] ^ random_word[21] ^ random_word[1] ^ random_word[0]};
            if (reset_n && !blocked) begin
                input_valid = random_word[0] | random_word[3];
                for (int bit_number = 0; bit_number < WIDTH; bit_number++)
                    input_payload[bit_number] = random_word[bit_number % 32] ^ (index[bit_number % 12]);
            end else if (!reset_n) begin
                input_valid = 0;
                input_payload = '1;
            end
            output_ready = random_word[2] & (random_word[7] | random_word[11]);
            @(negedge clk);
        end
        reset_n = 1;
        input_valid = 0;
        output_ready = 1;
        repeat (5) @(negedge clk);
        if (!control_empty || !candidate_empty || queued.size() != 0 || pushes != pops + flushed ||
            pops < 1000 || flushes < 10 || simultaneous < 100 || upstream_stalls < 500 || downstream_stalls < 500)
            $fatal(1, "incomplete coverage for command parity storage and reset recovery");
        $display("NATIVE_COMMAND_CAPTURE_PASS cycles=%0d pushes=%0d pops=%0d flushed=%0d flushes=%0d simultaneous=%0d upstream_stalls=%0d downstream_stalls=%0d",
                 cycles, pushes, pops, flushed, flushes, simultaneous, upstream_stalls, downstream_stalls);
        $finish;
    end
endmodule
