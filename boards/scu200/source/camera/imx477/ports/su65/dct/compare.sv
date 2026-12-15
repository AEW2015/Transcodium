`timescale 1ns/1ps
// Check the serial stream against all four untouched generated RTL pipelines.
module compare;
    logic clk=0, reset=1, is16=0, inverse=0, cos12=0, in_valid=0, ref_valid=0;
    always #2.5 clk = ~clk;
    logic signed [17:0] sample_in;
    wire signed [17:0] sample_out;
    wire in_ready, out_valid;
    su65_dct dut(.*);

    logic signed [17:0] vec [0:15];
    wire signed [17:0] vec8 [0:7];
    wire signed [17:0] f8 [0:7], i8 [0:7], f16 [0:15], i16 [0:15];
    wire f8v, i8v, f16v, i16v;
    for (genvar j=0; j<8; j++) assign vec8[j] = vec[j];
    av1_fdct16_pipe ref_f16(clk,reset,ref_valid && is16 && !inverse,cos12,vec,f16v,f16);
    av1_idct16_pipe ref_i16(clk,reset,ref_valid && is16 && inverse,cos12,vec,i16v,i16);
    av1_fdct8_pipe ref_f8(clk,reset,ref_valid && !is16 && !inverse,cos12,vec8,f8v,f8);
    av1_idct8_pipe ref_i8(clk,reset,ref_valid && !is16 && inverse,cos12,vec8,i8v,i8);

    integer cycle=0, submitted=0, expected=0, checked=0, n=8;
    integer due [0:255];
    logic signed [17:0] golden [0:255];
    always @(posedge clk) begin
        cycle = cycle+1;
        if (reset) begin
            submitted=0;
            expected=0;
            checked=0;
        end else begin
            if (in_ready !== 1) $fatal(1,"unexpected input bubble");
            if (ref_valid) begin
                for (int k=0; k<n; k++)
                    due[(submitted+k)%256] = cycle + 6*(n+4) - (n-1) + k;
                submitted = submitted+n;
            end
            if (f8v || i8v || f16v || i16v) begin
                for (int k=0; k<n; k++) begin
                    golden[expected%256] = is16 ? (inverse ? i16[k] : f16[k]) :
                                                   (inverse ? i8[k] : f8[k]);
                    expected=expected+1;
                end
            end
            if (out_valid !== ((checked<submitted) && due[checked%256]==cycle))
                $fatal(1,"order or timing at cycle=%0d checked=%0d valid=%b",cycle,checked,out_valid);
            if (out_valid) begin
                if (checked>=expected || (^sample_out === 1'bx) || sample_out !== golden[checked%256])
                    $fatal(1,"mismatch n=%0d inverse=%0d cos12=%0d sample=%0d got=%0d expected=%0d",
                           n,inverse,cos12,checked,sample_out,golden[checked%256]);
                checked=checked+1;
            end
        end
    end

    integer seed=347013, vectors=0, count=192;
    task automatic run_mode(input [2:0] mode);
        begin
            {is16,inverse,cos12} = mode;
            n = is16 ? 16 : 8;
            for (int i=0; i<count; i++) begin
                for (int j=0; j<n; j++) begin
                    if (i<n) vec[j] = j==i ? -131072 : 0;
                    else case (i-n)
                        0: vec[j] = 0;
                        1: vec[j] = 131071;
                        2: vec[j] = -131072;
                        3: vec[j] = j%2 ? 131071 : -131072;
                        4: vec[j] = j%2 ? 32767 : -32768;
                        default: case (i%3)
                            0: vec[j] = $random(seed);
                            1: vec[j] = $random(seed)%1021;
                            2: vec[j] = $random(seed)%32768;
                        endcase
                    endcase
                end
                for (int j=0; j<n; j++) begin
                    if (i>=count/2 && ($random(seed) & 3)==0) begin
                        in_valid=0;
                        ref_valid=0;
                        repeat (1+($random(seed)&7)) @(negedge clk);
                    end
                    in_valid=1;
                    sample_in=vec[j];
                    ref_valid=j==n-1;
                    @(negedge clk);
                end
                vectors=vectors+1;
            end
            in_valid=0;
            ref_valid=0;
            repeat (6*(n+4)) @(negedge clk);
            if (checked!=submitted || checked!=expected)
                $fatal(1,"not drained, expected=%0d checked=%0d sent=%0d",expected,checked,submitted);
        end
    endtask

    initial begin
        if ($value$plusargs("vectors=%d",count)) $display("vectors per mode=%0d",count);
        repeat (3) @(negedge clk);
        // Reset mid-vector while previous vectors are in flight.
        reset=0;
        in_valid=1;
        sample_in=-17;
        repeat (53) @(negedge clk);
        reset=1;
        in_valid=0;
        @(negedge clk);
        reset=0;
        for (int i=0; i<8; i++) run_mode({i[0],i[1],i[2]});
        repeat (130) @(negedge clk);
        if (checked!=96*count) $fatal(1,"wrong sample count");
        $display("PASS vectors=%0d samples=%0d vector_latency_16=120 vector_latency_8=72 II=1",vectors,checked);
        $finish;
    end
endmodule
