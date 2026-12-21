#!/usr/bin/env python3
"""Add an opt-in direct decision path using the newest committed residual context."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from stage_residual_bypass_feedback import BRIDGE, candidate as direct_bypass, change, controls


BASE_BRIDGE_SHA256 = "181af82dafd8f9e81665b6047379506da46905cf097bae123cfe97d2c1cf5c8f"
ENTROPY = "avc_i_row_cross_entropy.sv"


def base_bridge():
    baseline, _ = controls()
    direct = direct_bypass(baseline)
    if sha256(direct).hexdigest() != BASE_BRIDGE_SHA256:
        raise ValueError("the joined VCL4 bridge differs from its checked source")
    return direct


def candidate(original):
    if sha256(original).hexdigest() != BASE_BRIDGE_SHA256:
        raise ValueError("expected the exact fused-window plus direct-bypass bridge")
    text = change(original.decode(), "module avc_cabac_residual_context (", """module avc_cabac_residual_context #(
    parameter bit ENABLE_RECENT_CONTEXT = 1'b0
) (""")
    text = change(text, "    input logic clk, rst,", "    input logic clk, rst,\n    input logic context_owner_active,")
    text = change(text, "    logic held_mps;", """    logic held_mps;
    logic recent_hit;
    logic [6:0] recent_context;

    if (ENABLE_RECENT_CONTEXT) begin : recent
        logic valid;
        logic [8:0] index;
        logic [6:0] context_data;
        always_ff @(posedge clk) begin
            // Other syntax workers share the context bank. Their ownership
            // ends the lifetime of any residual-only cached value.
            if (rst || !context_owner_active) valid <= 1'b0;
            else if (update_valid) begin
                valid <= 1'b1;
                index <= update_index;
                context_data <= {update_state, update_mps};
            end
        end
        assign recent_hit = valid && context_owner_active && request_context == index;
        assign recent_context = context_data;
    end else begin : no_recent
        assign recent_hit = 1'b0;
        assign recent_context = '0;
    end

    wire forward_recent = request_valid && request_ready && request_mode == 2'd0 && recent_hit;""")
    text = change(text, "    assign lookup_valid = request_valid && request_ready && request_mode == 0;",
                  "    assign lookup_valid = request_valid && request_ready && request_mode == 0 && !forward_recent;")
    text = change(text, "    assign cmd_valid = !rst && (phase == COMMAND || forward_cached || forward_bypass);",
                  "    assign cmd_valid = !rst && (phase == COMMAND || forward_cached || forward_bypass || forward_recent);")
    text = change(text, "    assign cmd_mode = forward_bypass ? 2'd1 : held_mode;",
                  "    assign cmd_mode = forward_recent ? 2'd0 : forward_bypass ? 2'd1 : held_mode;")
    text = change(text, "    assign {cmd_state, cmd_mps} = forward_bypass ? '0 :",
                  "    assign {cmd_state, cmd_mps} = forward_recent ? recent_context : forward_bypass ? '0 :")
    return change(text, """                {held_state, held_mps} <= '0;
                if (request_mode == 0) phase <= CONTEXT;
                else if (forward_bypass && cmd_ready) phase <= RESPONSE;
                else phase <= COMMAND;""", """                {held_state, held_mps} <= forward_recent ? recent_context : '0;
                if (request_mode == 0 && !forward_recent) phase <= CONTEXT;
                else if ((forward_bypass || forward_recent) && cmd_ready) phase <= RESPONSE;
                else phase <= COMMAND;""").encode()


def enable_entropy(original):
    return change(original, "    avc_cabac_residual_context bridge (\n        .clk, .rst(local_rst),",
                  "    avc_cabac_residual_context #(.ENABLE_RECENT_CONTEXT(1'b1)) bridge (\n"
                  "        .clk, .rst(local_rst), .context_owner_active(phase == RESIDUAL),")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new generated residual context bridge file")
    args = parser.parse_args()
    with args.output.open("xb") as stream:
        stream.write(candidate(base_bridge()))
