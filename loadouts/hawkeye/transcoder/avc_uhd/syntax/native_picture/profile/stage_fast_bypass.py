"""Allow an accepted CABAC bypass command to consume an available source bit."""

from stage_row_cross import change


def bypass(source):
    text = change(source, "    logic [9:0] bypass_offset;\n",
                  "    logic [9:0] bypass_offset;\n    logic accept_bypass, consume_bypass_bit;\n")
    text = change(text, "    assign bit_ready = !rst && (phase == INITIALIZE || phase == DECODE_BYPASS || phase == RENORMALIZE);",
                  """    assign accept_bypass = cmd_valid && cmd_ready && cmd_mode == BYPASS;
    assign consume_bypass_bit = bit_valid && (accept_bypass || phase == DECODE_BYPASS);
    assign bit_ready = !rst && (phase == INITIALIZE || phase == DECODE_BYPASS ||
                               phase == RENORMALIZE || accept_bypass);""")
    text = change(text, "                        BYPASS: phase <= DECODE_BYPASS;",
                  "                        BYPASS: if (!bit_valid) phase <= DECODE_BYPASS;")
    text = change(text, """                DECODE_BYPASS: if (bit_valid) begin
                    cod_offset <= bypass_bin ? 9'(bypass_offset - {1'b0, cod_range}) : shifted_offset;
                    rsp_bin <= bypass_bin;
                    rsp_valid <= 1'b1;
                    phase <= AWAIT_COMMAND;
                end
""", """                DECODE_BYPASS: if (bit_valid) phase <= AWAIT_COMMAND;
""")
    return change(text, """                default: phase <= AWAIT_START;
            endcase
""", """                default: phase <= AWAIT_START;
            endcase
            if (consume_bypass_bit) begin
                cod_offset <= bypass_bin ? 9'(bypass_offset - {1'b0, cod_range}) : shifted_offset;
                rsp_bin <= bypass_bin;
                rsp_valid <= 1'b1;
            end
""")
