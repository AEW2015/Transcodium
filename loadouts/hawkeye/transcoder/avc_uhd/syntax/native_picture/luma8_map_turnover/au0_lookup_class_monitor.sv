module au0_lookup_class_monitor (
    input logic clk, rst, begin_slice, end_slice, residual,
    input logic request_valid, request_ready, response_valid, response_ready,
    input logic lookup_valid, cmd_valid, cmd_ready,
    input logic [1:0] request_mode, retiring_mode,
    input logic [8:0] request_index, retiring_index
);
    int stream;
    int unsigned decision_requests[12], lookups[12], turnovers[12], direct_turnovers[12], no_replacement[12];
    int unsigned bypass_no_replacement;
    logic [3:0] request_class, retiring_class;
    wire accept = request_valid && request_ready;
    wire retire = response_valid && response_ready;

    function automatic logic [3:0] category(input logic [8:0] index);
        if (index >= 85 && index <= 92) return 0;   // I16 coded-block flag
        if (index >= 105 && index <= 133) return 1; // I16 SIG
        if (index >= 166 && index <= 194) return 2; // I16 LAST
        if (index >= 402 && index <= 416) return 3; // LUMA8 SIG
        if (index >= 417 && index <= 425) return 4; // LUMA8 LAST
        if (index >= 97 && index <= 104) return 5;  // Chroma coded-block flag
        if (index >= 149 && index <= 165) return 6; // Chroma SIG
        if (index >= 210 && index <= 226) return 7; // Chroma LAST
        if (index >= 227 && index <= 246) return 8; // I16 levels
        if (index >= 426 && index <= 435) return 9; // LUMA8 levels
        if (index >= 257 && index <= 275) return 10;// Chroma levels
        return 11;
    endfunction

    assign request_class = category(request_index);
    assign retiring_class = category(retiring_index);
    initial begin
        stream = $fopen("lookup-classes.log", "w");
        if (stream == 0) $fatal(1, "could not open lookup class log");
    end
    always @(posedge clk) begin
        if (rst || begin_slice) begin
            decision_requests <= '{default: 0};
            lookups <= '{default: 0};
            turnovers <= '{default: 0};
            direct_turnovers <= '{default: 0};
            no_replacement <= '{default: 0};
            bypass_no_replacement <= 0;
        end else if (end_slice) begin
            for (int k = 0; k < 12; ++k)
                $fdisplay(stream, "%0d %0d %0d %0d %0d %0d", k, decision_requests[k], lookups[k], turnovers[k],
                          direct_turnovers[k], no_replacement[k]);
            $fdisplay(stream, "%0d", bypass_no_replacement);
        end else if (residual) begin
            if (accept && request_mode == 0) begin
                decision_requests[request_class] <= decision_requests[request_class] + 1;
                if (lookup_valid) lookups[request_class] <= lookups[request_class] + 1;
                if (retire) begin
                    turnovers[request_class] <= turnovers[request_class] + 1;
                    if (cmd_valid && cmd_ready)
                        direct_turnovers[request_class] <= direct_turnovers[request_class] + 1;
                end
            end
            if (retire && !accept) begin
                if (retiring_mode == 0) no_replacement[retiring_class] <= no_replacement[retiring_class] + 1;
                else if (retiring_mode == 1) bypass_no_replacement <= bypass_no_replacement + 1;
                else $fatal(1, "unsupported terminating command in a residual worker");
            end
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_lookup_class_monitor lookup_class_monitor (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .residual(entropy.phase == 4'd6), .request_valid(entropy.request_valid), .request_ready(entropy.request_ready),
    .response_valid(entropy.response_valid), .response_ready(entropy.response_ready),
    .lookup_valid(entropy.bridge.lookup_valid), .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready),
    .request_mode(entropy.request_mode), .request_index(entropy.request_context),
    .retiring_mode(entropy.bridge.held_mode), .retiring_index(entropy.bridge.update_index)
);
