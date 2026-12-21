module au0_header_lookahead_monitor (
    input logic clk, rst, enabled, begin_slice, end_slice, done_error, abort_lookahead,
    input logic claim, pending, prior_pixel_pending, pixel_credit, pixel_request, pixel_response, header_taken,
    input logic terminal_valid, syntax_issue,
    input logic [3:0] entropy_phase
);
    int stream;
    int unsigned claims, requests, responses, headers, commits;
    int unsigned syntax_before_pixel, commands_before_pixel, finished_headers_waiting_pixel;
    int unsigned syntax_before_prior_retire, commands_before_prior_retire;
    int unsigned phases[12];

    initial begin
        stream = $fopen("header-lookahead.log", "w");
        if (stream == 0) $fatal(1, "could not open native header overlap log");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            claims <= 0;
            requests <= 0;
            responses <= 0;
            headers <= 0;
            commits <= 0;
            syntax_before_pixel <= 0;
            commands_before_pixel <= 0;
            finished_headers_waiting_pixel <= 0;
            syntax_before_prior_retire <= 0;
            commands_before_prior_retire <= 0;
            phases <= '{default: 0};
        end else if (end_slice) begin
            if (enabled && !done_error && (abort_lookahead || pending || claims != headers || requests != headers ||
                                          responses != headers || commits != headers))
                $fatal(1, "native end-of-slice left unmatched syntax/pixel/header owners");
            $fdisplay(stream, "%0d %0d %0d %0d %0d %0d %0d %0d %0d %0d", claims, requests, responses,
                      headers, commits, syntax_before_pixel, commands_before_pixel, finished_headers_waiting_pixel,
                      syntax_before_prior_retire, commands_before_prior_retire);
            for (int index = 0; index < 12; ++index) $fdisplay(stream, "%0d %0d", index, phases[index]);
        end else begin
            if (entropy_phase < 12) phases[entropy_phase] <= phases[entropy_phase] + 1;
            if (claim) claims <= claims + 1;
            if (pixel_request) requests <= requests + 1;
            if (pixel_response) responses <= responses + 1;
            if (header_taken) headers <= headers + 1;
            if (terminal_valid) commits <= commits + 1;
            if (enabled && pending && !pixel_credit && commits != 0) begin
                if (entropy_phase >= 2 && entropy_phase <= 4) begin
                    syntax_before_pixel <= syntax_before_pixel + 1;
                    if (syntax_issue) commands_before_pixel <= commands_before_pixel + 1;
                    if (prior_pixel_pending) begin
                        syntax_before_prior_retire <= syntax_before_prior_retire + 1;
                        if (syntax_issue) commands_before_prior_retire <= commands_before_prior_retire + 1;
                    end
                end
                if (entropy_phase == 5) finished_headers_waiting_pixel <= finished_headers_waiting_pixel + 1;
            end
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_header_lookahead_monitor header_lookahead_monitor_inst (
    .clk, .rst, .enabled(ENABLE_HEADER_LOOKAHEAD), .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .done_error, .abort_lookahead, .claim(lookahead_claim), .pending(lookahead_pending),
    .prior_pixel_pending(lookahead_prior_pixel_pending), .pixel_credit(lookahead_pixel_granted),
    .pixel_request(pixel_request_valid && pixel_request_ready), .pixel_response(pixel_response_valid && pixel_response_ready),
    .header_taken(header_valid && header_ready), .terminal_valid(mb_terminate_valid), .syntax_issue(entropy.cmd_valid && entropy.cmd_ready),
    .entropy_phase(entropy.phase)
);
