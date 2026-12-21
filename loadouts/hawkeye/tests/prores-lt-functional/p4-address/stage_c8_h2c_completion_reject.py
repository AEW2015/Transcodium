#!/usr/bin/env python3
"""Retire malformed P4 H2C completions from local sampled decisions."""

import json

from stage import replace
from stage_c2h_ar import HERE, digest


BASE = "b5f7c2f97ad4a46f48b51b2da25a878339e503154902d431889b79a15dc5d879"
H2C = "prepared/native_dma/hawkeye_dma_h2c.sv"
CONTROL_SHA = "10c960d7496f1241412a68c70e91c070cc126c52a80fd160ae98f4090b27ab76"
PROOF = HERE / "c8-h2c-completion-reject-directed.json"


def candidate(original):
    if digest(original) != CONTROL_SHA:
        raise ValueError("expected the exact b5f7 P4 H2C receive engine")
    source = replace(original.decode(), "    logic capture_low, capture_high;", """    (* preserve, dont_retime *) logic capture_low, capture_completion;
    logic capture_high;""")
    source = replace(source, "    wire receive_now = online && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);",
                     """    wire rejected_completion = capture_completion && !capture_low;
    wire receive_now = online && !rejected_completion && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);""")
    source = replace(source, """    // Completion validation drives only these local registers. The following
    // cycle commits the indexed payload, even on back-to-back RX beats.""", """    // Commit accepted payload at the existing edge. A sampled malformed
    // completion blocks its successor before the terminal state changes.""")
    source = replace(source, "            capture_low <= 0;\n", "            capture_low <= 0;\n            capture_completion <= 0;\n")
    source = replace(source, "            capture_low <= receive_header || receive_body;\n",
                     "            capture_low <= receive_header || receive_body;\n"
                     "            capture_completion <= state == RECEIVE && receive_now && rx_completion;\n")
    source = replace(source, "        else if (count_header) packet_halves <= completion_halves - 1'b1;\n"
                     "        else if (count_body) packet_halves <= packet_halves - continuation;",
                     "        else if (!rejected_completion && count_header) packet_halves <= completion_halves - 1'b1;\n"
                     "        else if (!rejected_completion && count_body) packet_halves <= packet_halves - continuation;")
    source = replace(source, """                RECEIVE: begin
                    watchdog <= watchdog + 1'b1;
                    if (!online || watchdog == WATCH_BITS'(COMPLETION_TIMEOUT)) begin""", """                RECEIVE: begin
                    watchdog <= watchdog + 1'b1;
                    if (rejected_completion) begin
                        status <= BAD_COMPLETION;
                        terminal_pending <= 1;
                        state <= QUARANTINE;
                    end else if (!online || watchdog == WATCH_BITS'(COMPLETION_TIMEOUT)) begin""")
    source = replace(source, "                    end else if (rx_completion) begin\n                        if (receive_header) begin",
                     "                    end else begin\n                        if (receive_header) begin")
    source = replace(source, """                        end else if (receive_body) begin""", """                        end
                        if (receive_body) begin""")
    return replace(source, """                        end else begin
                            status <= BAD_COMPLETION;
                            terminal_pending <= 1;
                            state <= QUARANTINE;
                        end
                    end
                end
                // Commit""", """                        end
                    end
                end
                // Commit""").encode()


def checked_sources(original, receipt=PROOF):
    revised = candidate(original)
    proof = json.loads(receipt.read_bytes())
    if (proof["parent_base_id"], proof["control_sha256"], proof["candidate_sha256"],
        proof["physical_hardware"], proof["faults_retired_one_cycle_later"],
        proof["accepted_beat_and_transport_latency_delta_cycles"]) != (BASE, CONTROL_SHA, digest(revised), False, 22, 0):
        raise ValueError("P4 malformed-completion source does not match its directed evidence")
    return {H2C: revised}
