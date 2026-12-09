#!/usr/bin/env python3
"""Forward a residual bypass request into an idle CABAC arithmetic slot."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
SYNTAX = HERE.parents[1]
AVC = SYNTAX.parent
sys.path.insert(0, str(SYNTAX / "native_row_cross"))
sys.path.insert(0, str(HERE.parent / "profile"))

from stage_context_handoff import bridge
from stage_fast_bypass import bypass
from stage_row_cross import change


BRIDGE = "avc_cabac_residual_context.sv"
ARITHMETIC = "avc_cabac_bin_decoder.sv"
CONTROL_BRIDGE_SHA256 = "6dc671eefec7ebfffb2f6e52f3906249b1ff3dbe861d7ef67c5742af8e368417"
CONTROL_ARITHMETIC_SHA256 = "b5e8120677a394462ae5699aa77952829b23d815dee81ee63ddd0ace46e8b566"


def controls():
    context = bridge((SYNTAX / "native_first" / BRIDGE).read_text()).encode()
    arithmetic = bypass((AVC / "cabac" / ARITHMETIC).read_text()).encode()
    if (sha256(context).hexdigest(), sha256(arithmetic).hexdigest()) != (CONTROL_BRIDGE_SHA256, CONTROL_ARITHMETIC_SHA256):
        raise ValueError("expected the exact original-AU0 context-handoff bridge and fast bypass arithmetic")
    return context, arithmetic


def candidate(control):
    if sha256(control).hexdigest() != CONTROL_BRIDGE_SHA256:
        raise ValueError("expected the exact profiled residual bridge")
    text = control.decode()
    text = change(text, "    logic forward_cached;", "    logic forward_cached, forward_bypass;\n    logic [1:0] held_mode;")
    text = change(text, """    assign cmd_valid = !rst && (phase == COMMAND || forward_cached);
    assign {cmd_state, cmd_mps} = forward_cached ? {cached_state, cached_mps} : {held_state, held_mps};""", """    // A bypass request has no context lookup. If arithmetic blocks, the
    // request is still accepted and the registered command holds its offer.
    assign forward_bypass = request_valid && request_ready && request_mode == 2'd1;
    assign cmd_valid = !rst && (phase == COMMAND || forward_cached || forward_bypass);
    assign cmd_mode = forward_bypass ? 2'd1 : held_mode;
    assign {cmd_state, cmd_mps} = forward_bypass ? '0 :
                                 forward_cached ? {cached_state, cached_mps} : {held_state, held_mps};""")
    text = change(text, "                cmd_mode <= request_mode;", "                held_mode <= request_mode;")
    text = change(text, "                phase <= request_mode == 0 ? CONTEXT : COMMAND;", """                if (request_mode == 0) phase <= CONTEXT;
                else if (forward_bypass && cmd_ready) phase <= RESPONSE;
                else phase <= COMMAND;""")
    return text.encode()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new generated residual bridge file")
    args = parser.parse_args()
    control, _ = controls()
    with args.output.open("xb") as stream:
        stream.write(candidate(control))
