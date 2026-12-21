"""Stage only the progressive LUMA8 significance/last map successor path."""


def change(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"expected one sealed LUMA8 map anchor for {before!r}")
    return text.replace(before, after)


def successor(text):
    text = change(text, """    logic [8:0] map_context, level_context;""", """    logic [8:0] map_context, level_context, prepared_last, prepared_next_sig;
    logic prepared_next_valid, map_response_offer, map_taken;
    logic [5:0] offered_position, next_position;""")
    text = change(text, """    assign bin_req_valid = !rst && (state == MAP_REQUEST || (state == LEVEL_WAIT && level_req));
    assign bin_req_mode = state == LEVEL_WAIT ? level_mode : 2'd0;
    assign bin_req_context = state != LEVEL_WAIT ? map_context : level_mode == 0 ? level_context + 9'd199 : 9'd0;""",
                  """    assign map_response_offer = state == MAP_RESPONSE && bin_rsp_valid && !bin_rsp_error &&
                                (bin_rsp_value ? !read_last : prepared_next_valid);
    assign bin_req_valid = !rst && (state == MAP_REQUEST || map_response_offer || (state == LEVEL_WAIT && level_req));
    assign bin_req_mode = state == LEVEL_WAIT ? level_mode : 2'd0;
    assign bin_req_context = map_response_offer ? (bin_rsp_value ? prepared_last : prepared_next_sig) :
                             state != LEVEL_WAIT ? map_context : level_mode == 0 ? level_context + 9'd199 : 9'd0;
    assign map_taken = bin_req_valid && bin_req_ready && (state == MAP_REQUEST || map_response_offer);
    assign offered_position = map_response_offer && !bin_rsp_value ? position + 6'd1 : position;
    assign next_position = offered_position + 6'd1;

    // The retiring bin selects a registered context. Table reads prepare the
    // following candidates at issue, before the current arithmetic response.
    always_ff @(posedge clk) if (map_taken) begin
        prepared_last <= 9'd417 + 9'(LAST_CTX[4*int'(offered_position)+:4]);
        prepared_next_sig <= 9'd402 + 9'(SIGNIFICANT_CTX[4*int'(next_position)+:4]);
        prepared_next_valid <= offered_position < 62;
    end""")
    text = change(text, """                        read_last <= 1;
                        state <= MAP_REQUEST;""", """                        read_last <= 1;
                        state <= map_taken ? MAP_RESPONSE : MAP_REQUEST;""")
    return change(text, """                        read_last <= 0;
                        state <= MAP_REQUEST;""", """                        read_last <= 0;
                        state <= map_taken ? MAP_RESPONSE : MAP_REQUEST;""")
