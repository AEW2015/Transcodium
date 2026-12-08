#!/usr/bin/env python3
"""Separate the measured C5 Bank A and PCIe control paths from bulk data."""

from argparse import ArgumentParser
from pathlib import Path

from stage_c2h_ar import PROJECT, checked_deck, digest, replace, write_decks


PARENT = "921fde4827fefd64f0e281d5cc9cbaf46641ac867b45f6be51ea1b5e25584a8f"
DMA = "prepared/native_dma"
C2H, H2C, TX = (f"{DMA}/hawkeye_dma_{name}.sv" for name in ("c2h", "h2c", "native_tx"))
C2H_TOP, H2C_TOP = (f"{DMA}/hawkeye_dma_{name}_top.sv" for name in ("c2h", "h2c"))
TRANSPORT = f"{DMA}/hawkeye_payload_transport.sv"
OUTPUT = "codec-rtl/prores_pcm_output_stage.sv"
READER = "codec-rtl/prores_memory_pcm.sv"
QSF = f"{PROJECT}.qsf"


def output_stage(source):
    anchor = "    surface_axi_channel #(.WIDTH(9),.DEPTH(32)) b_queue ("
    source = replace(source, anchor, """    logic staged_bvalid, staged_bready;
    logic [8:0] staged_b;
    hawkeye_pr_read_buffer #(.WIDTH(9), .PARITY_STORAGE(1'b1)) stage_egress_b (
        .clk(memory_clk), .reset_n(!memory_rst), .input_valid(e_bvalid), .input_ready(e_bready),
        .input_payload({bid,bresp}), .output_valid(staged_bvalid), .output_ready(staged_bready),
        .output_payload(staged_b), .empty());
""" + anchor)
    return replace(source, ".s_valid(e_bvalid),.s_ready(e_bready),.s_data({bid,bresp})",
                   ".s_valid(staged_bvalid),.s_ready(staged_bready),.s_data(staged_b)")


def pixel_stage(source):
    anchor = "    native_stream_async_fifo #(.WIDTH(33), .DEPTH(128)) pixels ("
    source = replace(source, anchor, """    logic pixel_queue_valid, pixel_queue_ready;
    logic [32:0] pixel_queue_input;
    hawkeye_pr_read_buffer #(.WIDTH(33), .PARITY_STORAGE(1'b1)) stage_pixel_data (
        .clk(memory_clk), .reset_n(!memory_rst), .input_valid(write_pixel), .input_ready(write_ready),
        .input_payload({write_last, write_value}), .output_valid(pixel_queue_valid), .output_ready(pixel_queue_ready),
        .output_payload(pixel_queue_input), .empty());
""" + anchor)
    return replace(source, ".w_clk(memory_clk), .w_reset_n(!memory_rst), .w_valid(write_pixel), .w_ready(write_ready),\n"
                           "        .w_data({write_last, write_value}),",
                   ".w_clk(memory_clk), .w_reset_n(!memory_rst), .w_valid(pixel_queue_valid), .w_ready(pixel_queue_ready),\n"
                   "        .w_data(pixel_queue_input),")


def gather_payload(source):
    source = replace(source, "output logic tx_valid, tx_sop, tx_eop,",
                     "output logic tx_valid, tx_sop, tx_eop, tx_offer,")
    source = replace(source, "    assign tx_valid = online && (state == SEND_FIRST || state == SEND_LAST || state == MARKER);",
                     "    assign tx_offer = state == SEND_FIRST || state == SEND_LAST || state == MARKER;\n"
                     "    assign tx_valid = online && tx_offer;")
    start = "                            // The saved one-hot slot drives each payload row directly."
    end = "                            if (expected_read_last)"
    capture = source[source.index(start):source.index(end)]
    source = replace(source, capture, "")
    anchor = "    always_ff @(posedge clk) begin\n        if (capture_response) begin"
    return replace(source, anchor, """    // Losing ownership still prevents the state and every TX issue from advancing.
    // A speculative buffer write on that edge remains private in quarantine.
    always_ff @(posedge clk) begin
        if (reset_n && state == WAIT_DATA && response_pending && response_good)
            for (int slot = 0; slot < 8; slot++)
                if (fill_slot[slot])
                    for (int lane = 0; lane < 32; lane++)
                        payload_buffer[slot][lane*8 +: 8] <=
                            32'(lane) < bytes_remaining_in_burst ? response_data[lane*8 +: 8] : 8'd0;
    end

""" + anchor)


def count_completion(source):
    source = replace(source, "output logic read_valid,", "output logic read_valid, read_offer,")
    source = replace(source, "    assign read_valid = state == REQUEST && online && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);",
                     "    assign read_offer = state == REQUEST;\n"
                     "    assign read_valid = read_offer && online && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);")
    source = replace(source, """    wire receive_now = state == RECEIVE && online && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);
    wire receive_header = receive_now && rx_completion && packet_halves == 0 && rx_header_ok;
    wire receive_body = receive_now && rx_completion && packet_halves != 0 && !rx_sop && !rx_error &&
                        rx_eop == (packet_halves <= 2);""", """    wire receive_now = online && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);
    wire count_header = state == RECEIVE && rx_completion && packet_halves == 0 && rx_header_ok;
    wire count_body = state == RECEIVE && rx_completion && packet_halves != 0 && !rx_sop && !rx_error &&
                      rx_eop == (packet_halves <= 2);
    wire receive_header = receive_now && count_header;
    wire receive_body = receive_now && count_body;""")
    for line in ("            packet_halves <= 0;\n", "                    packet_halves <= 0;\n",
                 "                            packet_halves <= completion_halves - 1'b1;\n",
                 "                            packet_halves <= packet_halves - continuation;\n"):
        source = replace(source, "\n" + line, "\n")
    anchor = "    // Freeze each paired write before driving the PCIe-clock CDC FIFO."
    return replace(source, anchor, """    // The receive count can be speculative. The live ownership check still
    // gates every payload capture and quarantines the transaction on failure.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) packet_halves <= 0;
        else if (state == REQUEST) packet_halves <= 0;
        else if (count_header) packet_halves <= completion_halves - 1'b1;
        else if (count_body) packet_halves <= packet_halves - continuation;
    end

""" + anchor)


def tx_data(source):
    source = replace(source, "input logic h2c_valid,", "input logic h2c_valid, h2c_offer,")
    source = replace(source, "input logic c2h_valid, c2h_sop, c2h_eop,", "input logic c2h_valid, c2h_sop, c2h_eop, c2h_offer,")
    source = replace(source, "else if (c2h_valid && c2h_sop && (!h2c_valid || prefer_c2h))",
                     "else if (c2h_offer && c2h_sop && (!h2c_offer || prefer_c2h))")
    source = replace(source, "else if (h2c_valid)", "else if (h2c_offer)")
    source = replace(source, "            hip_tx_tlp <= 0;\n", "")
    source = replace(source, "                hip_tx_tlp <= selected_tlp;\n", "")
    anchor = "    assign issued = reset_n && link_ready && ready_delayed && selected_valid;"
    return replace(source, anchor, """    // Keep the owner check in the issue path. Invalid offered beats may
    // update the payload register, which the HIP observes only with valid.
    always_ff @(posedge clk) hip_tx_tlp <= selected_tlp;

""" + anchor)


def link_offers(sources):
    c2h = replace(sources[C2H_TOP].decode(), "output logic tx_valid, tx_sop, tx_eop,",
                  "output logic tx_valid, tx_sop, tx_eop, tx_offer,")
    c2h = replace(c2h, ".tx_valid, .tx_sop, .tx_eop, .tx_issue,", ".tx_valid, .tx_sop, .tx_eop, .tx_offer, .tx_issue,")
    h2c = replace(sources[H2C_TOP].decode(), "output logic read_valid,", "output logic read_valid, read_offer,")
    h2c = replace(h2c, ".read_valid, .read_issue, .read_tlp,", ".read_valid, .read_offer, .read_issue, .read_tlp,")
    fabric = sources[TRANSPORT].decode()
    fabric = replace(fabric, "logic read_valid, read_issue, write_valid, write_issue, write_sop, write_eop;",
                     "logic read_valid, read_offer, read_issue, write_valid, write_offer, write_issue, write_sop, write_eop;")
    fabric = replace(fabric, ".read_valid, .read_issue, .read_tlp,", ".read_valid, .read_offer, .read_issue, .read_tlp,")
    fabric = replace(fabric, ".tx_eop(write_eop), .tx_issue(write_issue)",
                     ".tx_eop(write_eop), .tx_offer(write_offer), .tx_issue(write_issue)")
    fabric = replace(fabric, ".h2c_valid(read_valid), .h2c_tlp(read_tlp)", ".h2c_valid(read_valid), .h2c_offer(read_offer), .h2c_tlp(read_tlp)")
    fabric = replace(fabric, ".c2h_empty(write_empty), .c2h_tlp(write_tlp)", ".c2h_empty(write_empty), .c2h_tlp(write_tlp), .c2h_offer(write_offer)")
    return {C2H_TOP: c2h.encode(), H2C_TOP: h2c.encode(), TRANSPORT: fabric.encode()}


def stage(control, output):
    decks = {kind: checked_deck(control / kind, PARENT) for kind in ("model-project", "fit-project")}
    fit_manifest, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if set(fit) != set(model) or any(data != model[name] for name, data in fit.items() if name != QSF):
        raise ValueError("C5 does not provide equivalent fit and model RTL sources")
    transforms = {OUTPUT: output_stage, READER: pixel_stage, C2H: gather_payload, H2C: count_completion, TX: tx_data}
    changed = {name: fn(fit[name].decode()).encode() for name, fn in transforms.items()}
    changed.update(link_offers(fit))
    # Let the fitter balance this capture's HIP-to-core and downstream M20K paths.
    fit[QSF] = replace(fit[QSF].decode(), "set_location_assignment FF_X21_Y31_N20 -to {pcie|application|rx_sample[97]}\n", "").encode()
    identity = {**fit_manifest["base_id_preimage"], "parent": PARENT, "quartus_qsf_sha256": digest(fit[QSF]),
                "response_cut_sources_sha256": {name: digest(data) for name, data in changed.items()},
                "released_pcie_capture_location": "pcie|application|rx_sample[97]"}
    return write_decks(output, decks, changed, identity)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.control.resolve(), args.output.resolve()))


if __name__ == "__main__":
    main()
