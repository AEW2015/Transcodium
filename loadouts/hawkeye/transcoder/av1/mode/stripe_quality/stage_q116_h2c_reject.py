#!/usr/bin/env python3
"""Use the staged H2C completion classifier to retire malformed beats."""

from argparse import ArgumentParser
from pathlib import Path

from replay_wide_av1_transport import replace
from stage_p1_wide_av1 import canonical, paired_sources, sha
from stage_q116_h2c_completion_capture import H2C


BASE = "a43436fe93f7a2495dd28f3c653ceb51fb749eb6b28c62fd24ec472b8e86da93"
CONTROL = "517efb0bfb8ff63c09a90a0f9f60b94cbd106d7c3ac5ab631acf74166096683e"


def control(paired):
    base, prep, _ = paired_sources(paired)
    model = paired / "model-project"
    preparation = prep["model-project"]
    original = (model / H2C).read_bytes()
    if (base != BASE or sha(canonical(preparation["base_id_preimage"])) != BASE or
            preparation["direct_files"][H2C] != CONTROL or sha(original) != CONTROL):
        raise ValueError("expected the exact a43436 H2C model and fit source pair")
    return model, original


def candidate(original):
    if sha(original) != CONTROL:
        raise ValueError("expected the exact a43436 H2C completion leaf")
    rtl = replace(original.decode(), "    logic capture_body, capture_high;",
                  "    logic capture_body, capture_high, capture_completion;")
    rtl = replace(rtl, "    wire receive_now = state == RECEIVE && online && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);",
                  """    wire capture_header = captured_header_envelope && captured_header_format && captured_header_requester &&
                          captured_header_length && captured_header_address;
    wire captured_bad_completion = capture_completion && !capture_header && !capture_body;
    wire receive_now = state == RECEIVE && !captured_bad_completion && online &&
                       watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);""")
    rtl = replace(rtl, "    // The feedback classifier still advances the receive state on this edge.",
                  "    // Good beats advance on this edge. A rejected beat blocks the next beat and\n"
                  "    // enters quarantine from the registered classifier one cycle later.")
    rtl = replace(rtl, "            capture_body <= 0;\n", "            capture_body <= 0;\n            capture_completion <= 0;\n")
    rtl = replace(rtl, "            capture_body <= receive_body;\n",
                  "            capture_body <= receive_body;\n            capture_completion <= receive_now && rx_completion;\n")
    rtl = replace(rtl, """    // Commit on the existing edge. Header data occupies the high half of
    // the ST beat, while a continuation begins in the low half.
    wire capture_header = captured_header_envelope && captured_header_format && captured_header_requester &&
                          captured_header_length && captured_header_address;""", """    // Commit on the existing edge. Header data occupies the high half of
    // the ST beat, while a continuation begins in the low half.""")
    rtl = replace(rtl, """                RECEIVE: begin
                    watchdog <= watchdog + 1'b1;
                    if (!online || watchdog == WATCH_BITS'(COMPLETION_TIMEOUT)) begin""", """                RECEIVE: begin
                    watchdog <= watchdog + 1'b1;
                    if (captured_bad_completion) begin
                        status <= BAD_COMPLETION;
                        terminal_pending <= 1;
                        state <= QUARANTINE;
                    end else if (!online || watchdog == WATCH_BITS'(COMPLETION_TIMEOUT)) begin""")
    rtl = replace(rtl, """                    end else if (rx_completion) begin
                        if (receive_header) begin
                            received_halves <= received_halves + 1'b1;
                            expected_completion_index <= expected_completion_index + 3'd1;
                            packet_halves <= completion_halves - 1'b1;
                        end else if (receive_body) begin""", """                    end else begin
                        // Header and body predicates are disjoint. Keep the
                        // requester comparison out of the body state change.
                        if (receive_header) begin
                            received_halves <= received_halves + 1'b1;
                            expected_completion_index <= expected_completion_index + 3'd1;
                            packet_halves <= completion_halves - 1'b1;
                        end
                        if (receive_body) begin""")
    return replace(rtl, """                        end else begin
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


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    _, original = control(args.paired)
    with args.output.open("xb") as stream:
        stream.write(candidate(original))
