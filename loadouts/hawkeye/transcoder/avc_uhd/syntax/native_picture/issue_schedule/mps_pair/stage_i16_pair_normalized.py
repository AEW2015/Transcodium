"""Stage normalized I16 SIG/LAST pairs over the exact Sony header-lookahead proof."""

from hashlib import sha256
from pathlib import Path

from stage_i16_pair_map import change, replacements as replace_maps


HERE = Path(__file__).resolve().parent
DECODER = "avc_cabac_bin_decoder_window.sv"
ENTROPY = "avc_i_row_cross_entropy.sv"
BANK = "avc_sony_i16_map_hot_context.sv"
BRIDGE = "avc_cabac_residual_context.sv"
MONITOR = "au0_window_monitor.sv"
MAP_MONITOR = "au0_map_hot_monitor.sv"
PINS = {
    DECODER: "3837a105f321cc711ba23bbbc376e6daa100f14b7fa59f73a1a45d9851e014bc",
    ENTROPY: "05556cf8edddd984bbe2b35aff5a2c3acdf29ba2371c148fe79bb68a62fd82f3",
    BANK: "cfbd514ec21eb2efb1fd8486e9e65043462c83de7877476b9b80cc2e5ee63119",
    BRIDGE: "dfbef8a7649d3ac0fe3383fed706b8e41d13980360269be735a4121b53c2a1e5",
    MONITOR: "bab189a04f4c9ae35e49ccef01a3408e47081d342c0b95ec3706d68f98f5fb8d",
    MAP_MONITOR: "49db6216c65594c2189543f1bc773200722a0aff28b5434dac6a1a8c9b734fa4",
}


def decoder(source):
    source = change(source, "    input logic cmd_mps,", """    input logic cmd_mps,
    input logic pair_command,
    input logic [6:0] pair_context,
    output logic pair_issued, rsp_pair, rsp_last_bin,
    output logic [6:0] rsp_last_context,""")
    source = change(source, "    logic enough;", """    logic enough;
    logic candidate_valid, candidate_first_bin, candidate_first_mps, candidate_second_bin, candidate_second_mps;
    logic pair_needs_bits;
    logic [5:0] candidate_first_state, candidate_second_state;
    logic [8:0] paired_range, paired_offset;

    avc_cabac_mps_pair pair_decode (
        .pair_request(pair_command && cmd_mode == DECISION), .cod_range, .cod_offset,
        .first_state(cmd_state), .first_mps(cmd_mps), .second_state(pair_context[6:1]),
        .second_mps(pair_context[0]), .same_context(1'b0), .pair_valid(candidate_valid),
        .first_bin(candidate_first_bin), .first_next_state(candidate_first_state), .first_next_mps(candidate_first_mps),
        .second_bin(candidate_second_bin), .second_next_state(candidate_second_state),
        .second_next_mps(candidate_second_mps), .next_range(paired_range), .next_offset(paired_offset),
        .second_needs_renorm(pair_needs_bits)
    );
    // This derivative pairs only a normalized second result. Keep the
    // existing shift, refill and source wait path available for serial work.
    assign pair_issued = request && candidate_valid && candidate_first_bin && !pair_needs_bits;""")
    source = change(source, "            rsp_bin <= 0;\n            rsp_context_valid <= 0;", """            rsp_bin <= 0;
            rsp_pair <= 0;
            rsp_last_bin <= 0;
            rsp_last_context <= 0;
            rsp_context_valid <= 0;""")
    source = change(source, "                AWAIT_COMMAND: if (request) begin\n                    rsp_bin <= 0;", """                AWAIT_COMMAND: if (request) begin
                    rsp_pair <= pair_issued;
                    rsp_bin <= 0;""")
    source = change(source, "                        DECISION: begin", """                        DECISION: if (pair_issued) begin
                            rsp_bin <= candidate_first_bin;
                            rsp_state <= candidate_first_state;
                            rsp_mps <= candidate_first_mps;
                            rsp_context_valid <= 1;
                            rsp_last_bin <= candidate_second_bin;
                            rsp_last_context <= {candidate_second_state, candidate_second_mps};
                            cod_range <= paired_range;
                            cod_offset <= paired_offset;
                            rsp_valid <= 1;
                        end else begin""")
    return source


def bank(source):
    source = change(source, "    input logic [6:0] write_context,", """    input logic [6:0] write_context,
    input logic second_write,
    input logic [8:0] second_index,
    input logic [6:0] second_context,
    input logic [8:0] lookup_index,
    output logic lookup_hit,
    output logic [6:0] lookup_context,
    output logic pair_hit,
    output logic [6:0] pair_context,""")
    source = change(source, "    logic sig_hit, last_hit;", """    logic sig_hit, last_hit;
    logic [8:0] pair_index;
    logic [4:0] pair_address, second_address, lookup_sig, lookup_last;
    logic pair_primary_forward, pair_secondary_forward, lookup_sig_hit, lookup_last_hit;

    assign pair_index = read_index + 9'd61;
    assign pair_address = pair_index[4:0] - LAST_FIRST[4:0];
    assign second_address = second_index[4:0] - LAST_FIRST[4:0];
    assign pair_primary_forward = write_valid && write_index == pair_index;
    assign pair_secondary_forward = second_write && second_index == pair_index;
    assign pair_hit = !reset && sig_hit && (pair_primary_forward || pair_secondary_forward || last_valid[pair_address]);
    assign pair_context = pair_secondary_forward ? second_context :
                          pair_primary_forward ? write_context : last_contexts[pair_address];

    // Keep the slow generic read coherent with the extra LAST write port.
    assign lookup_sig = lookup_index[4:0] - SIG_FIRST[4:0];
    assign lookup_last = lookup_index[4:0] - LAST_FIRST[4:0];
    assign lookup_sig_hit = lookup_index >= SIG_FIRST && lookup_index <= SIG_LAST && sig_valid[lookup_sig];
    assign lookup_last_hit = lookup_index >= LAST_FIRST && lookup_index <= LAST_LAST && last_valid[lookup_last];
    assign lookup_hit = !reset && (lookup_sig_hit || lookup_last_hit);
    assign lookup_context = lookup_sig_hit ? significant_contexts[lookup_sig] :
                            second_write && second_index == lookup_index ? second_context : last_contexts[lookup_last];""")
    source = change(source, "        end else if (write_valid) begin", "        end else begin")
    source = change(source, "if (write_index >= SIG_FIRST && write_index <= SIG_LAST)",
                    "if (write_valid && write_index >= SIG_FIRST && write_index <= SIG_LAST)")
    source = change(source, "if (write_index >= LAST_FIRST && write_index <= LAST_LAST)",
                    "if (write_valid && write_index >= LAST_FIRST && write_index <= LAST_LAST)")
    source = change(source, "                last_contexts[last_write] <= write_context;\n            end", """                last_contexts[last_write] <= write_context;
            end
            if (second_write) begin
                last_valid[second_address] <= 1;
                last_contexts[second_address] <= second_context;
            end""")
    return source


def bridge(source):
    source = change(source, "    input logic [6:0] hot_context,", """    input logic [6:0] hot_context,
    input logic pair_write,
    input logic [8:0] pair_index,
    input logic [6:0] pair_context,""")
    source = change(source, "            else if (update_valid) begin", """            else if (pair_write) begin
                valid <= 1'b1;
                index <= pair_index;
                context_data <= pair_context;
            end else if (update_valid) begin""")
    source = change(source, "    wire forward_recent = accept_request && request_mode == 2'd0 && (forward_updated || recent_hit);", """    wire forward_pair = accept_request && request_mode == 2'd0 && pair_write && request_context == pair_index;
    wire forward_recent = accept_request && request_mode == 2'd0 && (forward_pair || forward_updated || recent_hit);""")
    source = change(source, "wire [6:0] decision_context = forward_updated ?", "wire [6:0] decision_context = forward_pair ? pair_context : forward_updated ?")
    return source


def entropy(source):
    source = change(source, "    logic [6:0] cache, context_bank[512];", """    logic [6:0] cache, context_bank[512];
    logic pair_hit, pair_issued, rsp_pair, rsp_last_bin, pair_write, pair_lookup_hit;
    logic [8:0] pair_write_index;
    logic [6:0] pair_context, rsp_last_context, pair_lookup_context;
    wire pair_command = phase == RESIDUAL && !transform_8x8 && request_valid && request_ready &&
                        request_mode == 2'd0 && pair_hit;
    assign pair_write = phase == RESIDUAL && update_valid[3] && rsp_pair;
    assign pair_write_index = update_index[3] + 9'd61;""")
    source = change(source, "        .cmd_valid, .cmd_ready, .cmd_mode, .cmd_state, .cmd_mps, .rsp_valid, .rsp_ready, .rsp_bin, .rsp_context_valid,",
                    "        .cmd_valid, .cmd_ready, .cmd_mode, .cmd_state, .cmd_mps, .rsp_valid, .rsp_ready, .rsp_bin, .rsp_context_valid,\n"
                    "        .pair_command, .pair_context, .pair_issued, .rsp_pair, .rsp_last_bin, .rsp_last_context,")
    source = change(source, "        .read_index(request_context), .read_hit(hot_map_hit), .read_context(hot_map_value)", """        .read_index(request_context), .read_hit(hot_map_hit), .read_context(hot_map_value),
        .second_write(pair_write), .second_index(pair_write_index), .second_context(rsp_last_context),
        .lookup_index(lookup_index[owner]), .lookup_hit(pair_lookup_hit), .lookup_context(pair_lookup_context),
        .pair_hit, .pair_context""")
    source = change(source, "        .clk, .rst(local_rst), .context_owner_active(phase == RESIDUAL), .hot_hit, .hot_context,",
                    "        .clk, .rst(local_rst), .context_owner_active(phase == RESIDUAL), .hot_hit, .hot_context,\n"
                    "        .pair_write, .pair_index(pair_write_index), .pair_context(rsp_last_context),")
    source = change(source, ".bin_rsp_ready(residual_rsp_ready[0]), .bin_rsp_value(response_bin), .bin_rsp_error(response_error),",
                    ".bin_rsp_ready(residual_rsp_ready[0]), .bin_rsp_value(response_bin), .bin_rsp_error(response_error),\n"
                    "        .bin_rsp_pair(rsp_valid && rsp_pair), .bin_rsp_last(rsp_last_bin),")
    source = change(source, "cache <= context_bank[lookup_index[owner]];",
                    "cache <= pair_lookup_hit ? pair_lookup_context : context_bank[lookup_index[owner]];")
    return source


def monitor(source):
    source = change(source, "    input logic clk, rst, begin_slice, end_slice,", "    input logic clk, rst, begin_slice, end_slice, done_error,")
    source = change(source, "    input logic cmd_valid, cmd_ready,", "    input logic cmd_valid, cmd_ready, pair_issued, pair_written,")
    source = change(source, "    int unsigned bits_consumed;", "    int unsigned bits_consumed, pairs, writes;\n    int pair_file;")
    source = change(source, "        output_file = $fopen", "        pair_file = $fopen(\"i16-pair.log\", \"w\");\n        output_file = $fopen")
    source = change(source, "            bits_consumed <= 0;", "            bits_consumed <= 0;\n            pairs <= 0;\n            writes <= 0;")
    source = change(source, "        end else if (end_slice) begin", """        end else if (end_slice) begin
            if (!done_error && pairs != writes) $fatal(1, "I16 pair did not retire both adaptations");
            $fdisplay(pair_file, "%0d %0d", pairs, writes);""")
    source = change(source, "            if (cmd_valid && cmd_ready) case (cmd_mode)",
                    "            if (pair_issued) pairs <= pairs + 1;\n            if (pair_written) writes <= writes + 1;\n"
                    "            if (cmd_valid && cmd_ready) case (cmd_mode)")
    source = change(source, "0: decisions <= decisions + 1;", "0: decisions <= decisions + (pair_issued ? 32'd2 : 32'd1);")
    source = change(source, ".cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready), .cmd_mode(entropy.cmd_mode),",
                    ".cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready), .cmd_mode(entropy.cmd_mode),\n"
                    "    .pair_issued(entropy.pair_issued), .pair_written(entropy.pair_write),")
    source = change(source, "    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),",
                    "    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready), .done_error,")
    return source


def map_monitor(source):
    source = change(source, "    input logic [6:0] proposed_context, authoritative_context", """    input logic [6:0] proposed_context, authoritative_context,
    input logic normal_write, pair_write, pair_read, generic_valid, generic_hit,
    input logic [8:0] normal_index, pair_index, generic_index,
    input logic [6:0] normal_context, pair_context, offered_last_context, old_last_context, generic_context""")
    source = change(source, "    int stream;", """    int stream;
    logic [28:0] second_written;
    logic [6:0] second_authority [29];
    wire [4:0] normal_column = normal_index[4:0] - 5'd6;
    wire [4:0] pair_column = pair_index[4:0] - 5'd6;
    wire [4:0] request_column = request_index[4:0] - 5'd6;
    wire [4:0] generic_column = generic_index[4:0] - 5'd6;
    wire [8:0] offered_last_index = request_index + 9'd61;
    wire [4:0] offered_last_column = offered_last_index[4:0] - 5'd6;
    wire requested_second = request_index >= 166 && request_index <= 194 && second_written[request_column];
    wire [6:0] newest = requested_second ? second_authority[request_column] : authoritative_context;
    wire [6:0] expected_last_context = pair_write && pair_index == offered_last_index ? pair_context :
                                       normal_write && normal_index == offered_last_index ? normal_context :
                                       second_written[offered_last_column] ? second_authority[offered_last_column] : old_last_context;

    // Check the extra writes independently of the DUT's index, bank read
    // selection and forward mux. The original bank still owns serial writes.
    always @(posedge clk) begin
        if (rst || begin_slice) second_written <= '0;
        else begin
            if (pair_read && offered_last_context != expected_last_context)
                $fatal(1, "paired LAST operand differs from ordered write history at %0d", offered_last_index);
            if (normal_write && normal_index >= 166 && normal_index <= 194) second_written[normal_column] <= 0;
            if (pair_write) begin
                if (pair_index < 166 || pair_index > 194 || normal_index + 9'd61 != pair_index || !normal_write)
                    $fatal(1, "paired update escaped the local LAST bank");
                second_written[pair_column] <= 1;
                second_authority[pair_column] <= pair_context;
            end
            if (generic_valid && generic_index >= 166 && generic_index <= 194) begin
                if (pair_write && pair_index == generic_index) begin
                    if (!generic_hit || generic_context != pair_context)
                        $fatal(1, "same-edge generic LAST lookup missed retiring paired state");
                end else if (second_written[generic_column] &&
                             (!generic_hit || generic_context != second_authority[generic_column]))
                    $fatal(1, "generic LAST lookup differs from paired write history");
            end
        end
    end""")
    source = change(source, "proposed_context != authoritative_context", "proposed_context != newest")
    source = change(source, "    .proposed_context(entropy.hot_context), .authoritative_context(entropy.context_bank[entropy.request_context])",
                    "    .proposed_context(entropy.hot_context), .authoritative_context(entropy.context_bank[entropy.request_context]),\n"
                    "    .normal_write(entropy.arithmetic_active && entropy.update_valid[entropy.owner]),\n"
                    "    .normal_index(entropy.update_index[entropy.owner]), .pair_write(entropy.pair_write),\n"
                    "    .normal_context({entropy.update_state[entropy.owner], entropy.update_mps[entropy.owner]}),\n"
                    "    .pair_read(entropy.pair_issued), .offered_last_context(entropy.pair_context),\n"
                    "    .old_last_context(entropy.context_bank[entropy.request_context + 9'd61]),\n"
                    "    .pair_index(entropy.pair_write_index), .pair_context(entropy.rsp_last_context),\n"
                    "    .generic_valid(entropy.context_lookup), .generic_index(entropy.lookup_index[entropy.owner]),\n"
                    "    .generic_hit(entropy.pair_lookup_hit), .generic_context(entropy.pair_lookup_context)")
    return source


def replacements(files):
    edits = {DECODER: decoder, ENTROPY: entropy, BANK: bank, BRIDGE: bridge, MONITOR: monitor, MAP_MONITOR: map_monitor}
    staged = replace_maps(files)
    for name, expected in PINS.items():
        control = files[name]
        if sha256(control).hexdigest() != expected:
            raise ValueError(f"normalized I16 pair requires the sealed {name}")
        staged[name] = edits[name](control.decode()).encode()
    staged["avc_cabac_mps_pair.sv"] = (HERE / "avc_cabac_mps_pair.sv").read_bytes()
    staged["au0_i16_pair_verify.sv"] = (HERE / "au0_i16_pair_verify.sv").read_bytes()
    return staged
