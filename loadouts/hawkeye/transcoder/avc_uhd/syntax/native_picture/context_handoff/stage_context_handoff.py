"""Forward the registered residual context-bank hit into the arithmetic command."""

from stage_row_cross import change


def bridge(text):
    text = change(text, "    input logic context_mps,\n", """    input logic context_mps,
    input logic context_cached,
    input logic [5:0] cached_state,
    input logic cached_mps,
""")
    text = change(text, "    phase_t phase;\n", """    phase_t phase;
    logic forward_cached;
    logic [5:0] held_state;
    logic held_mps;
""")
    text = change(text, "    assign cmd_valid = !rst && phase == COMMAND;", """    assign forward_cached = !rst && phase == CONTEXT && context_valid && context_cached;
    assign cmd_valid = !rst && (phase == COMMAND || forward_cached);
    assign {cmd_state, cmd_mps} = forward_cached ? {cached_state, cached_mps} : {held_state, held_mps};""")
    text = change(text, "                {cmd_state, cmd_mps} <= '0;",
                  "                {held_state, held_mps} <= '0;")
    return change(text, """                {cmd_state, cmd_mps} <= {context_state, context_mps};
                phase <= COMMAND;""", """                if (forward_cached && cmd_ready) phase <= RESPONSE;
                else begin
                    // Freeze the offered state if arithmetic cannot accept the warm command.
                    {held_state, held_mps} <= context_cached ? {cached_state, cached_mps} : {context_state, context_mps};
                    phase <= COMMAND;
                end""")


def entropy(text):
    return change(text, """        .lookup_valid(lookup_valid[3]), .lookup_index(lookup_index[3]), .context_valid, .context_state, .context_mps,
        .update_valid(update_valid[3])""", """        .lookup_valid(lookup_valid[3]), .lookup_index(lookup_index[3]), .context_valid, .context_state, .context_mps,
        .context_cached(context_known), .cached_state(cache[6:1]), .cached_mps(cache[0]),
        .update_valid(update_valid[3])""")
