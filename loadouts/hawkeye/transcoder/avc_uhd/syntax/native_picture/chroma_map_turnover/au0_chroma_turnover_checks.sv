module au0_chroma_turnover_checks (
    input logic clk, rst, begin_slice, end_slice,
    input logic i16_offer, i16_accept, i8_offer, i8_accept,
    input logic [1:0] i16_kind, i8_kind,
    input logic cmd_valid, cmd_ready
);
    int stream;
    int unsigned offers [3], accepts [3], arithmetic_command;
    wire [1:0] kind = i16_offer ? i16_kind : i8_kind;
    wire admitted = i16_accept || i8_accept;

    initial begin
        stream = $fopen("chroma-turnover.log", "w");
        if (stream == 0) $fatal(1, "could not open chroma turnover log");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            offers <= '{default: 0};
            accepts <= '{default: 0};
            arithmetic_command <= 0;
        end else if (end_slice) begin
            $fdisplay(stream, "%0d %0d %0d %0d %0d %0d %0d", offers[0], offers[1], offers[2],
                      accepts[0], accepts[1], accepts[2], arithmetic_command);
        end else if (i16_offer || i8_offer) begin
            if ((i16_offer && i8_offer) || kind == 3) $fatal(1, "ambiguous chroma successor owner or syntax kind");
            offers[kind] <= offers[kind] + 1;
            if (admitted) begin
                accepts[kind] <= accepts[kind] + 1;
                if (cmd_valid && cmd_ready) arithmetic_command <= arithmetic_command + 1;
            end
        end
    end
endmodule

// One synthetic chroma worker covers forced backpressure, response bubbles,
// fault suppression and slice reset while the exact native model runs.
/* verilator lint_off DECLFILENAME */
module au0_chroma_turnover_directed (input logic clk, rst);
    logic [4:0] cycle;
    logic start_ready, req_valid, rsp_ready, valid, err, last;
    logic [1:0] mode;
    logic [8:0] index;
    wire test_reset = rst || cycle == 10;
    wire start = cycle == 0 || cycle == 11;
    wire request_ready = cycle == 3 || (cycle >= 7 && cycle <= 10) || cycle == 13 || cycle == 14;
    wire response = cycle == 5 || (cycle >= 8 && cycle <= 10) || cycle == 14;
    wire symbol = cycle == 5 || cycle == 8 || cycle == 10 || cycle == 14;
    wire sink = cycle == 16;

    avc_cabac_chroma420_residual unit (
        .clk, .rst(test_reset), .start_valid(start), .start_ready, .coded_pattern(2'd2),
        .left_available(1'b0), .left_pcm(1'b0), .top_available(1'b0), .top_pcm(1'b0),
        .left_dc_coded('0), .top_dc_coded('0), .left_ac_coded('0), .top_ac_coded('0),
        .bin_req_valid(req_valid), .bin_req_ready(request_ready), .bin_req_mode(mode), .bin_req_context(index),
        .bin_rsp_valid(response), .bin_rsp_ready(rsp_ready), .bin_rsp_value(symbol), .bin_rsp_error(cycle == 14),
        .block_valid(valid), .block_ready(sink), .block_index(), .block_coded(), .block_significant(), .block_levels(),
        .block_last(last), .block_error(err)
    );

    task automatic check_request(input logic [8:0] expected);
        if (!req_valid || mode != 0 || index != expected || valid)
            $fatal(1, "chroma directed cycle %0d: expected map context %0d", cycle, expected);
    endtask

    always @(posedge clk) begin
        if (rst) cycle <= 0;
        else if (cycle < 18) begin
            cycle <= cycle + 1'b1;
            case (cycle)
                0, 11, 17: if (!start_ready || req_valid || rsp_ready || valid)
                    $fatal(1, "chroma directed reset or terminal retained stale state");
                2, 3, 13: check_request(9'd100);
                4: if (req_valid || !rsp_ready) $fatal(1, "chroma speculated across a missing response");
                5, 6, 7: begin
                    check_request(9'd149);
                    if (rsp_ready != (cycle == 5)) $fatal(1, "held successor kept the old response aperture");
                end
                8: check_request(9'd210);
                9: check_request(9'd150);
                10: if (start_ready || req_valid || rsp_ready || valid)
                    $fatal(1, "chroma did not cancel the outstanding successor on reset");
                14: if (req_valid || !rsp_ready || valid)
                    $fatal(1, "chroma offered a replacement on a failed CBF response");
                15, 16: if (!valid || !err || !last || req_valid || rsp_ready)
                    $fatal(1, "chroma error result did not hold through sink backpressure");
                default: ;
            endcase
            if (cycle == 17) $display("CHROMA_MAP_TURNOVER_DIRECTED_PASS held_first=1 held_successor=1 response_stall=1 fallthrough=2 reset=1 fault=1 held_result=1");
        end
    end
endmodule
/* verilator lint_on DECLFILENAME */

bind sony_native_row_pixels_tb au0_chroma_turnover_directed chroma_turnover_directed (.clk, .rst);
bind sony_native_row_pixels_tb au0_chroma_turnover_checks chroma_turnover_checks (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .i16_offer(entropy.intra16.chroma.offered_map),
    .i16_accept(entropy.intra16.chroma.offered_map && entropy.intra16.chroma.accepted_map),
    .i8_offer(entropy.intra8.chroma.offered_map),
    .i8_accept(entropy.intra8.chroma.offered_map && entropy.intra8.chroma.accepted_map),
    .i16_kind(entropy.intra16.chroma.map_kind), .i8_kind(entropy.intra8.chroma.map_kind),
    .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready)
);
