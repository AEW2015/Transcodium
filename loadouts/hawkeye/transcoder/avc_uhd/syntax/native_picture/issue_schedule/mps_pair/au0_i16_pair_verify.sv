module au0_i16_pair_verify (
    input logic clk, reset,
    input logic issue, retire, rsp_valid, rsp_pair, rsp_bin, rsp_last_bin,
    input logic [8:0] request_index, retire_first_index, retire_last_index,
    input logic [6:0] first_context, second_context, rsp_first_context, rsp_last_context,
    input logic [8:0] cod_range, cod_offset
);
    `include "avc_cabac_tables.svh"

    logic pending;
    logic [8:0] expected_first_index, expected_range, expected_offset;
    logic [6:0] expected_first_context, expected_last_context;
    logic expected_last_bin;

    // Compute two successive regular intervals directly. This intentionally
    // does not use the parallel quadrant selection in the candidate decoder.
    wire [8:0] first_width = {1'b0, RANGE_LPS[first_context[6:1]][cod_range[7:6]]};
    wire [8:0] first_range = cod_range - first_width;
    wire [8:0] last_width = {1'b0, RANGE_LPS[second_context[6:1]][first_range[7:6]]};
    wire [8:0] last_mps_range = first_range - last_width;
    wire last_lps = cod_offset >= last_mps_range;
    wire [8:0] last_range = last_lps ? last_width : last_mps_range;
    wire [8:0] last_offset = last_lps ? cod_offset - last_mps_range : cod_offset;
    wire [5:0] first_next_state = first_context[6:1] < 6'd62 ? first_context[6:1] + 6'd1 : first_context[6:1];
    wire [5:0] last_next_state = last_lps ? TRANS_LPS[second_context[6:1]] :
                                 (second_context[6:1] < 6'd62 ? second_context[6:1] + 6'd1 : second_context[6:1]);

    always @(posedge clk) begin
        if (reset) pending <= 0;
        else begin
            if (rsp_valid && rsp_pair) begin
                if (!pending || !rsp_bin || rsp_last_bin != expected_last_bin ||
                    rsp_first_context != expected_first_context || rsp_last_context != expected_last_context ||
                    cod_range != expected_range || cod_offset != expected_offset)
                    $fatal(1, "I16 pair differs from two ordered CABAC decisions at context %0d", expected_first_index);
            end
            if (retire) begin
                if (!pending || !rsp_valid || !rsp_pair || retire_first_index != expected_first_index ||
                    retire_last_index != expected_first_index + 9'd61)
                    $fatal(1, "I16 pair writeback lost its original SIG or LAST identity");
                pending <= 0;
            end
            if (issue) begin
                if ((pending && !retire) || request_index < 105 || request_index > 133 ||
                    !first_context[0] || cod_offset >= first_range || !first_range[8] || !last_range[8])
                    $fatal(1, "I16 pair issued with an unsupported first bin or bit credit");
                expected_first_index <= request_index;
                expected_range <= last_range;
                expected_offset <= last_offset;
                expected_first_context <= {first_next_state, first_context[0]};
                expected_last_context <= {last_next_state, second_context[0] ^ (last_lps && second_context[6:1] == 0)};
                expected_last_bin <= second_context[0] ^ last_lps;
                pending <= 1;
            end
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_i16_pair_verify pair_state_scoreboard (
    .clk, .reset(entropy.local_rst), .issue(entropy.pair_issued), .retire(entropy.pair_write),
    .rsp_valid(entropy.rsp_valid), .rsp_pair(entropy.rsp_pair), .rsp_bin(entropy.rsp_bin), .rsp_last_bin(entropy.rsp_last_bin),
    .request_index(entropy.request_context), .retire_first_index(entropy.update_index[3]),
    .retire_last_index(entropy.pair_write_index), .first_context({entropy.cmd_state, entropy.cmd_mps}),
    .second_context(entropy.pair_context), .rsp_first_context({entropy.rsp_state, entropy.rsp_mps}),
    .rsp_last_context(entropy.rsp_last_context), .cod_range(entropy.arithmetic_range), .cod_offset(entropy.arithmetic_offset)
);
