module pr_probe_tb;
    logic clk = 0;
    logic reset = 1;
    logic [15:0] data_in = 0;
    wire [15:0] a_out, b_out, observed;

    always #4 clk = ~clk;
    persona_a a (.clk(clk), .reset(reset), .data_in(data_in), .data_out(a_out));
    persona_b b (.clk(clk), .reset(reset), .data_in(data_in), .data_out(b_out));
    hawkeye_pr_probe boot (.clk_125m(clk), .observed(observed));

    logic [15:0] previous_stimulus;
    logic [15:0] expected_observed;
    initial begin
        @(posedge clk);
        #1;
        if ({a_out, b_out, observed} !== '0)
            $fatal(1, "startup reset outputs a=%h b=%h observed=%h", a_out, b_out, observed);

        for (int i = 0; i < 64; i++) begin
            @(negedge clk);
            reset = (i == 33);
            data_in = 16'hffe0 + 16'(i);
            previous_stimulus = data_in;
            @(posedge clk);
            #1;
            if (a_out !== (reset ? 16'd0 : previous_stimulus + 16'hc53a))
                $fatal(1, "persona A cycle %0d data=%h out=%h", i, previous_stimulus, a_out);
            if (b_out !== (reset ? 16'd0 : previous_stimulus ^ 16'h5ac3))
                $fatal(1, "persona B cycle %0d data=%h out=%h", i, previous_stimulus, b_out);
            expected_observed = i < 15 ? 16'd0 : 16'hc53a + 16'(i - 15);
            if (observed !== expected_observed)
                $fatal(1, "static registered observation cycle %0d got=%h want=%h", i, observed, expected_observed);
        end
        $display("HAWKEYE_PR_PROBE_PASS observed registered outputs, persona A/B and reset");
        $finish;
    end
endmodule
