#!/usr/bin/env python3
"""Split the exact q116 H2C payload capture from its header feedback cone."""

from argparse import ArgumentParser
import json
from pathlib import Path

from replay_wide_av1_transport import replace
from stage_p1_wide_av1 import canonical, paired_sources, sha


BASE = "bfeef5f38c34c5ba727eab4b3a8a356a18f209726496a89308689ef9e3326892"
H2C = "prepared/native_dma/hawkeye_dma_h2c.sv"
H2C_SHA = "9156bfc9c90692f49a434fc271f393608cd9dfe75de0311827c5035e40d36bc9"


def control(paired):
    base, preparation, _ = paired_sources(paired)
    model = paired / "model-project"
    prep = preparation["model-project"]
    original = (model / H2C).read_bytes()
    if base != BASE or sha(canonical(prep["base_id_preimage"])) != BASE or prep["direct_files"][H2C] != H2C_SHA:
        raise ValueError("expected the exact routed bfeef5f3 q116 model and fit source pair")
    return model, original


def candidate(original):
    if sha(original) != H2C_SHA:
        raise ValueError("expected the exact q116 H2C completion leaf")
    rtl = replace(original.decode(), "    logic capture_low, capture_high;", """    (* preserve *) logic captured_header_envelope, captured_header_format, captured_header_requester;
    (* preserve *) logic captured_header_length, captured_header_address;
    logic capture_body, capture_high;""")
    rtl = replace(rtl, """    wire rx_header_ok = rx_sop && !rx_eop && !rx_error && completion_type == 8'h4a &&
                        !rx_tlp[14] && rx_tlp[47:44] == 0 &&
                        rx_tlp[43:32] == {3'd0, remaining_halves, 4'd0} &&
                        rx_tlp[95:80] == request_id && rx_tlp[79:72] == DMA_TAG &&
                        rx_tlp[70:68] == expected_completion_index && rx_tlp[67:64] == 0 &&
                        completion_dwords[9:7] == 0 && completion_dwords[2:0] == 0 &&
                        completion_dwords != 0 && completion_halves <= remaining_halves;""", """    wire header_format = completion_type == 8'h4a && !rx_tlp[14] && rx_tlp[47:44] == 0;
    wire header_requester = rx_tlp[95:80] == request_id && rx_tlp[79:72] == DMA_TAG;
    wire header_address = rx_tlp[70:68] == expected_completion_index && rx_tlp[67:64] == 0;
    wire header_length = rx_tlp[43:32] == {3'd0, remaining_halves, 4'd0} &&
                         completion_dwords[9:7] == 0 && completion_dwords[2:0] == 0 &&
                         completion_dwords != 0 && completion_halves <= remaining_halves;""")
    rtl = replace(rtl, "    wire receive_header = receive_now && rx_completion && packet_halves == 0 && rx_header_ok;", """    wire header_envelope = receive_now && rx_valid && packet_halves == 0 && rx_sop && !rx_eop && !rx_error;
    wire receive_header = header_envelope && header_format && header_requester && header_length && header_address;""")
    return replace(rtl, """    // Completion validation drives only these local registers. The following
    // cycle commits the indexed payload, even on back-to-back RX beats.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            capture_low <= 0;
            capture_high <= 0;
        end else begin
            capture_low <= receive_header || receive_body;
            capture_high <= receive_body && continuation == 2;
        end
    end

    always_ff @(posedge clk) begin
        captured_index <= received_halves[3:0];
        captured_low <= receive_header ? rx_tlp[255:128] : rx_tlp[127:0];
        captured_high <= rx_tlp[255:128];
        if (capture_low)
            payload[captured_index] <= captured_low;
        if (capture_high)
            payload[captured_index + 4'd1] <= captured_high;
    end""", """    // Snapshot each header check with the raw payload halves and their index.
    // The feedback classifier still advances the receive state on this edge.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            captured_header_envelope <= 0;
            captured_header_format <= 0;
            captured_header_requester <= 0;
            captured_header_length <= 0;
            captured_header_address <= 0;
            capture_body <= 0;
            capture_high <= 0;
        end else begin
            captured_header_envelope <= header_envelope;
            captured_header_format <= header_format;
            captured_header_requester <= header_requester;
            captured_header_length <= header_length;
            captured_header_address <= header_address;
            capture_body <= receive_body;
            capture_high <= receive_body && continuation == 2;
        end
    end

    // Commit on the existing edge. Header data occupies the high half of
    // the ST beat, while a continuation begins in the low half.
    wire capture_header = captured_header_envelope && captured_header_format && captured_header_requester &&
                          captured_header_length && captured_header_address;
    always_ff @(posedge clk) begin
        captured_index <= received_halves[3:0];
        captured_low <= rx_tlp[127:0];
        captured_high <= rx_tlp[255:128];
        if (capture_header || capture_body)
            payload[captured_index] <= capture_header ? captured_high : captured_low;
        if (capture_high)
            payload[captured_index + 4'd1] <= captured_high;
    end""").encode()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=Path)
    parser.add_argument("output", type=Path, help="new H2C source file")
    args = parser.parse_args()
    _, original = control(args.paired.resolve())
    with args.output.open("xb") as stream:
        stream.write(candidate(original))
