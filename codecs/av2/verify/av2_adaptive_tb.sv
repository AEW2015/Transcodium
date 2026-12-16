`timescale 1ns/1ps
// Test the CDF update pipeline, actual tile stream and parallel cost path.
module av2_adaptive_tb;
    logic clk = 0, reset = 1, q1, in_valid = 0, in_ready, in_last, in_literal;
    logic [6:0] in_row;
    logic [3:0] in_symbol, out_symbol;
    logic [4:0] in_nsyms, out_nsyms;
    logic [14:0] in_lo, in_hi, frozen_lo, frozen_hi, out_lo, out_hi;
    logic out_last, out_literal, out_valid;
    logic byte_ready = 0, allow = 0;
    wire code_ready, cost_ready, code_error, cost_error, byte_valid, first, last;
    wire [7:0] data;
    wire [18:0] length;
    wire out_ready = code_ready && allow;
    wire accept = out_valid && out_ready;
    always #5 clk = !clk;
    av2_adaptive dut (.*);

    av2_range #(.FAST(1)) coder (
        .clk, .rst(reset), .abort(1'b0), .in_valid(accept), .in_ready(code_ready),
        .in_last(out_last), .in_literal(out_literal), .in_symbol(out_symbol),
        .in_nsyms(out_nsyms), .in_cdf_prev(out_lo), .in_cdf_cur(out_hi),
        .out_valid(byte_valid), .out_ready(byte_ready), .out_first(first),
        .out_last(last), .out_data(data), .error(code_error), .length()
    );
    av2_range #(.FAST(1), .COUNT_ONLY(1)) cost (
        .clk, .rst(reset), .abort(1'b0), .in_valid(accept), .in_ready(cost_ready),
        .in_last(out_last), .in_literal(out_literal), .in_symbol(out_symbol),
        .in_nsyms(out_nsyms), .in_cdf_prev(frozen_lo), .in_cdf_cur(frozen_hi),
        .out_valid(), .out_ready(1'b1), .out_first(), .out_last(),
        .out_data(), .error(cost_error), .length
    );

    // literal | row | symbol | alphabet | frozen lo/hi | adapted lo/hi
    logic [76:0] tokens [0:32767];
    logic [7:0] coded [0:32767];
    integer bank, count, coded_size, frozen_size;
    logic [31:0] rng = 32'hcdf477;
    task automatic randomize_bits;
        begin
            rng = rng ^ (rng << 13);
            rng = rng ^ (rng >> 17);
            rng = rng ^ (rng << 5);
        end
    endtask

    task automatic clear;
        begin
            @(negedge clk);
            reset = 1;
            in_valid = 0;
            allow = 0;
            byte_ready = 0;
            @(posedge clk);
            #1;
            if (in_ready !== 0 || out_valid !== 0 || byte_valid !== 0 ||
                code_error !== 0 || cost_error !== 0 || length !== 1)
                $fatal(1,"reset left pending state");
        end
    endtask

    task automatic offer(input integer i);
        begin
            {in_literal,in_row,in_symbol,in_nsyms,in_lo,in_hi} = tokens[i][76:30];
            in_last = i == count-1;
            in_valid = 1;
        end
    endtask

    task automatic interrupted_update(input integer delay_cycles);
        begin
            clear();
            @(negedge clk);
            reset = 0;
            offer(0);
            #1;
            if (in_ready !== 1) $fatal(1,"initial issue failed");
            repeat (delay_cycles) begin
                @(negedge clk);
                in_valid = 0;
            end
            // Cancel at prepare, commit and after commit with output stalled.
        end
    endtask

    task automatic replay(input bit cancel);
        integer issued, served, emitted, cycles, blocked, held, input_stalls;
        logic [76:0] target;
        logic [70:0] prior_token;
        logic [9:0] prior_byte;
        logic waiting, stalled_token, stalled_byte;
        begin
            clear();
            issued = 0;
            served = 0;
            emitted = 0;
            cycles = 0;
            blocked = 0;
            held = 0;
            input_stalls = 0;
            waiting = 0;
            stalled_token = 0;
            stalled_byte = 0;
            while (cancel ? held < 12 : emitted < coded_size) begin
                @(negedge clk);
                reset = 0;
                cycles++;
                if (cycles > count*40) $fatal(1,"timeout at token %0d",served);
                randomize_bits();
                if (waiting || (issued < count && (issued < 128 || |rng[3:2])))
                    offer(issued);
                else in_valid = 0;
                allow = (cycles%197) >= 17 && rng[6:4] != 0;
                byte_ready = !cancel && rng[1:0] != 0 && (cycles%137) >= 15;
                #1;
                if (code_error !== 0 || cost_error !== 0) $fatal(1,"coder error");
                waiting = in_valid && !in_ready;
                if (waiting) input_stalls++;
                if (in_valid && in_ready) issued++;
                if (stalled_token && (!out_valid ||
                    {out_last,out_literal,out_symbol,out_nsyms,frozen_lo,frozen_hi,out_lo,out_hi}
                        !== prior_token)) $fatal(1,"stalled token changed %0d",served);
                stalled_token = out_valid && !out_ready;
                prior_token = {out_last,out_literal,out_symbol,out_nsyms,frozen_lo,frozen_hi,out_lo,out_hi};
                if (stalled_token) blocked++;
                if (out_valid) begin
                    if (served >= issued) $fatal(1,"unexpected token");
                    target = tokens[served];
                    if (out_last !== (served == count-1) || out_literal !== target[76] ||
                        {out_symbol,out_nsyms,frozen_lo,frozen_hi} !== target[68:30])
                        $fatal(1,"tag or frozen interval mismatch at token %0d",served);
                    if (!out_literal && ((out_symbol && out_lo !== target[29:15]) ||
                        (out_symbol+1 < out_nsyms && out_hi !== target[14:0])))
                        $fatal(1,"token %0d row %0d expected %0d..%0d got %0d..%0d",
                               served,target[75:69],target[29:15],target[14:0],out_lo,out_hi);
                    if (accept) begin
                        if (cost_ready !== 1) $fatal(1,"cost path fell behind at %0d",served);
                        served++;
                    end
                end
                if (stalled_byte && (!byte_valid || {first,last,data} !== prior_byte))
                    $fatal(1,"stalled byte changed at %0d",emitted);
                stalled_byte = byte_valid && !byte_ready;
                prior_byte = {first,last,data};
                if (stalled_byte) held++;
                if (byte_valid) begin
                    if (first !== (emitted == 0) || last !== (emitted == coded_size-1) ||
                        data !== coded[emitted]) $fatal(1,"byte mismatch at %0d",emitted);
                    if (byte_ready) emitted++;
                end
            end
            @(posedge clk);
            #1;
            if (!cancel) begin
                if (served != count || issued != count || length !== frozen_size ||
                    !blocked || !held || !input_stalls || byte_valid || out_valid)
                    $fatal(1,"served %0d/%0d frozen cost %0d expected %0d",
                           served,count,length,frozen_size);
                $display("AV2_ADAPTIVE_RTL_PASS q=%0d tokens=%0d bytes=%0d frozen=%0d token_stalls=%0d byte_stalls=%0d",
                         bank,count,emitted,length,blocked,held);
            end
        end
    endtask

    initial begin
        if (!$value$plusargs("BANK=%d",bank) || !$value$plusargs("COUNT=%d",count) ||
            !$value$plusargs("CODED=%d",coded_size) || !$value$plusargs("FROZEN=%d",frozen_size))
            $fatal(1,"missing test parameters");
        q1 = bank;
        $readmemh("tokens.hex",tokens,0,count-1);
        $readmemh("bytes.hex",coded,0,coded_size-1);
        interrupted_update(0);
        interrupted_update(1);
        interrupted_update(2);
        replay(1);
        replay(0);
        replay(0);  // dirty bank, different stalls
        $finish;
    end
endmodule
