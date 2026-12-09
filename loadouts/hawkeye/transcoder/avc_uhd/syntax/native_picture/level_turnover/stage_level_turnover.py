"""Stage residual coefficient-level response/request turnover on the sealed AU0 controls."""


def change(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"expected one sealed level-turnover anchor for {before!r}")
    return text.replace(before, after)


def level(text):
    text = change(text, "    bin_kind_t bin_kind;", """    bin_kind_t bin_kind, next_kind, offer_kind;
    logic has_next, next_offer;""")
    text = change(text, "    assign in_ready = !rst && state == IDLE;", """    always_comb begin
        next_kind = bin_kind;
        has_next = 1;
        case (bin_kind)
            FIRST: next_kind = bin_rsp_value ? UNARY : SIGN;
            UNARY: if (!bin_rsp_value) next_kind = SIGN;
                   else if (magnitude == 14) next_kind = ESCAPE_PREFIX;
            ESCAPE_PREFIX: if (bin_rsp_value) has_next = escape_count != 14;
                           else next_kind = escape_count == 0 ? SIGN : ESCAPE_SUFFIX;
            ESCAPE_SUFFIX: if (escape_count == 1) next_kind = SIGN;
            default: has_next = 0;
        endcase
    end

    assign in_ready = !rst && state == IDLE;""")
    text = change(text, """    assign bin_req_valid = !rst && state == REQUEST;
    assign bin_rsp_ready = !rst && state == RESPONSE;""",
                  """    assign bin_rsp_ready = !rst && state == RESPONSE;
    assign next_offer = bin_rsp_ready && bin_rsp_valid && !bin_rsp_error && has_next;
    assign bin_req_valid = !rst && (state == REQUEST || next_offer);
    assign offer_kind = next_offer ? next_kind : bin_kind;""")
    text = change(text, "assign bin_req_mode = bin_kind inside", "assign bin_req_mode = offer_kind inside")
    text = change(text, "assign bin_req_context = bin_kind == FIRST ? first_context : bin_kind == UNARY ? continuation_context : 9'd0;",
                  "assign bin_req_context = offer_kind == FIRST ? first_context : offer_kind == UNARY ? continuation_context : 9'd0;")
    begin = text.index("                RESPONSE: if (bin_rsp_valid) begin")
    stop = text.index("                OUTPUT:", begin)
    return text[:begin] + """                RESPONSE: if (bin_rsp_valid) begin
                    // An unaccepted lookahead becomes the same registered request on the next cycle.
                    state <= next_offer && bin_req_ready ? RESPONSE : REQUEST;
                    bin_kind <= next_kind;
                    if (bin_rsp_error) begin
                        out_error <= 1;
                        state <= OUTPUT;
                    end else case (bin_kind)
                        FIRST: if (bin_rsp_value) magnitude <= 2;
                        UNARY: if (bin_rsp_value) magnitude <= magnitude + 1'b1;
                        ESCAPE_PREFIX: begin
                            if (bin_rsp_value) begin
                                if (!has_next) begin
                                    out_error <= 1;
                                    state <= OUTPUT;
                                end else escape_count <= escape_count + 1'b1;
                            end else if (escape_count != 0) escape_bits <= 1;
                        end
                        ESCAPE_SUFFIX: begin
                            escape_bits <= shifted_escape[13:0];
                            escape_count <= escape_count - 1'b1;
                            if (escape_count == 1)
                                magnitude <= 16'(shifted_escape) + 16'd14;
                        end
                        SIGN: begin
                            if (magnitude > 16'd32768 || (magnitude == 16'd32768 && !bin_rsp_value))
                                out_error <= 1;
                            else
                                out_level <= bin_rsp_value ? -$signed(magnitude) : $signed(magnitude);
                            state <= OUTPUT;
                        end
                        default: begin
                            out_error <= 1;
                            state <= OUTPUT;
                        end
                    endcase
                end
""" + text[stop:]


def bridge(text):
    text = change(text, """    wire forward_recent = request_valid && request_ready && request_mode == 2'd0 && recent_hit;

    assign request_ready = !rst && phase == IDLE;""", """    wire retiring = response_valid && response_ready;
    wire accept_request = request_valid && request_ready;
    // At a repeated context, the current response is newer than either the
    // replicated recent value or the bank that commits on this edge.
    wire forward_updated = accept_request && request_mode == 2'd0 && update_valid && request_context == update_index;
    wire forward_recent = accept_request && request_mode == 2'd0 && (forward_updated || recent_hit);
    wire [6:0] decision_context = forward_updated ? {rsp_state, rsp_mps} : recent_context;

    assign request_ready = !rst && (phase == IDLE || (retiring && !response_error));""")
    text = change(text, "forward_recent ? recent_context : forward_bypass ? '0 :",
                  "forward_recent ? decision_context : forward_bypass ? '0 :")
    text = change(text, "response_error = rsp_error || (cmd_mode == 0 && !rsp_context_valid);",
                  "response_error = rsp_error || (held_mode == 0 && !rsp_context_valid);")
    text = change(text, "update_valid = response_valid && response_ready && cmd_mode == 0 && !response_error;",
                  "update_valid = retiring && held_mode == 0 && !response_error;")
    return change(text, """        if (rst) phase <= IDLE;
        else case (phase)
            IDLE: if (request_valid) begin
                update_index <= request_context;
                held_mode <= request_mode;
                {held_state, held_mps} <= forward_recent ? recent_context : '0;
                if (request_mode == 0 && !forward_recent) phase <= CONTEXT;
                else if ((forward_bypass || forward_recent) && cmd_ready) phase <= RESPONSE;
                else phase <= COMMAND;
            end
            CONTEXT:""", """        if (rst) phase <= IDLE;
        else if (accept_request) begin
            update_index <= request_context;
            held_mode <= request_mode;
            {held_state, held_mps} <= forward_recent ? decision_context : '0;
            if (request_mode == 0 && !forward_recent) phase <= CONTEXT;
            else if ((forward_bypass || forward_recent) && cmd_ready) phase <= RESPONSE;
            else phase <= COMMAND;
        end else case (phase)
            IDLE: ;
            CONTEXT:""")
