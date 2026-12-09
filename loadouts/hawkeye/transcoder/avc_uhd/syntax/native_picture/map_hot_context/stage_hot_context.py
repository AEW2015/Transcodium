"""Overlay the selected SIG/LAST context read without changing the sealed map worker."""


def change(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"expected one pinned hot-context anchor for {before!r}")
    return text.replace(before, after)


def bridge(text):
    text = change(text, "    input logic context_owner_active,",
                  """    input logic context_owner_active,
    input logic hot_hit,
    input logic [6:0] hot_context,""")
    text = change(text, """    wire [6:0] decision_context = forward_updated ? {rsp_state, rsp_mps} : recent_context;""",
                  """    wire forward_hot = accept_request && request_mode == 2'd0 && context_owner_active && hot_hit && !forward_recent;
    wire forward_decision = forward_recent || forward_hot;
    wire [6:0] decision_context = forward_updated ? {rsp_state, rsp_mps} :
                                  forward_recent ? recent_context : hot_context;""")
    text = change(text, "request_mode == 0 && !forward_recent;", "request_mode == 0 && !forward_decision;")
    text = change(text, "phase == COMMAND || forward_cached || forward_bypass || forward_recent",
                  "phase == COMMAND || forward_cached || forward_bypass || forward_decision")
    text = change(text, "assign cmd_mode = forward_recent ?", "assign cmd_mode = forward_decision ?")
    text = change(text, "assign {cmd_state, cmd_mps} = forward_recent ?", "assign {cmd_state, cmd_mps} = forward_decision ?")
    text = change(text, "{held_state, held_mps} <= forward_recent ?", "{held_state, held_mps} <= forward_decision ?")
    text = change(text, "if (request_mode == 0 && !forward_recent)", "if (request_mode == 0 && !forward_decision)")
    return change(text, "((forward_bypass || forward_recent) && cmd_ready)", "((forward_bypass || forward_decision) && cmd_ready)")


def entropy(text):
    return change(text, """    avc_cabac_residual_context #(.ENABLE_RECENT_CONTEXT(1'b1)) bridge (
        .clk, .rst(local_rst), .context_owner_active(phase == RESIDUAL), .request_valid, .request_ready, .request_mode, .request_context,""",
                  """    logic hot_hit;
    logic [6:0] hot_context;
    avc_sony_i16_map_hot_context hot_map_context (
        .clk, .reset(local_rst),
        .write_valid(arithmetic_active && update_valid[owner]), .write_index(update_index[owner]),
        .write_context({update_state[owner], update_mps[owner]}),
        .read_index(request_context), .read_hit(hot_hit), .read_context(hot_context)
    );

    avc_cabac_residual_context #(.ENABLE_RECENT_CONTEXT(1'b1)) bridge (
        .clk, .rst(local_rst), .context_owner_active(phase == RESIDUAL), .hot_hit, .hot_context,
        .request_valid, .request_ready, .request_mode, .request_context,""")
