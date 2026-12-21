#!/usr/bin/env python3
"""Separate the exact P2 H2C receive counters from TLP issue and live owner control."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

from stage_leaf import replace


P2_BASE = "0d7de291b9102d7e6a76e7cd69a9876abffa6f4e02d221b44361c5723b3a366e"
H2C = "prepared/native_dma/hawkeye_dma_h2c.sv"
TX = "prepared/native_dma/hawkeye_dma_native_tx.sv"
H2C_SHA = "e75add6e9687592ba9470f55c93b98354895e0b8c84f9ea5ba36056cc8ed336c"
TX_SHA = "f40c458e348238a8fa1c4a9393ed139d0b07872fdc73a41e94501baa7c8c07a4"
BENCH_SHA = "dbaf60c8692e664914d61ac125b55419afcf4677a8a040c4b51363a0347624a4"


def digest(data):
    return sha256(data).hexdigest()


def candidate(h2c: bytes) -> bytes:
    if digest(h2c) != H2C_SHA:
        raise ValueError("expected the exact 128-byte P2 H2C leaf")
    source = replace(h2c.decode(), """    wire receive_now = state == RECEIVE && online && !completion_timed_out && rx_completion;
    wire receive_header = receive_now && receive_header_shape;
    wire receive_body = receive_now && receive_body_shape;""", """    wire count_header = state == RECEIVE && rx_completion && receive_header_shape;
    wire count_body = state == RECEIVE && rx_completion && receive_body_shape;
    wire receive_now = online && !completion_timed_out;
    wire receive_header = receive_now && count_header;
    wire receive_body = receive_now && count_body;""")
    source = replace(source, "\n            received_halves <= 0;\n            packet_halves <= 0;", "")
    source = replace(source, "\n                    received_halves <= 0;\n                    packet_halves <= 0;", "")
    source = replace(source, """                        if (receive_header_shape) begin
                            received_halves <= received_halves + 1'b1;
                            packet_halves <= completion_halves[3:0] - 1'b1;
                        end else if (receive_body_shape) begin
                            received_halves <= new_halves;
                            packet_halves <= packet_halves - continuation;
                            if (new_halves == issued_request_halves) begin""", """                        if (receive_body_shape) begin
                            if (new_halves == issued_request_halves) begin""")
    source = replace(source, """                                state <= RECEIVE_DRAIN;
                            end
                        end else begin
                            status <= BAD_COMPLETION;""", """                                state <= RECEIVE_DRAIN;
                            end
                        end else if (!receive_header_shape) begin
                            status <= BAD_COMPLETION;""")
    anchor = "    // Freeze each paired write before driving the PCIe-clock CDC FIFO."
    return replace(source, anchor, """    // The counters are private to this request. Clear them before a request
    // can be accepted, independently of arbitration. A shaped RX beat on the
    // abort edge may advance these counters, but quarantine prevents reuse.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            received_halves <= 0;
            packet_halves <= 0;
        end else if (state == REQUEST) begin
            received_halves <= 0;
            packet_halves <= 0;
        end else if (count_header) begin
            received_halves <= received_halves + 1'b1;
            packet_halves <= completion_halves[3:0] - 1'b1;
        end else if (count_body) begin
            received_halves <= new_halves;
            packet_halves <= packet_halves - continuation;
        end
    end

""" + anchor).encode()


def checked_candidate(h2c: bytes, receipt_path: Path) -> bytes:
    source = candidate(h2c)
    receipt = json.loads(receipt_path.read_text())
    expected = {"base_id": P2_BASE, "schema": 1, "physical_hardware": False, "clock_by_clock_exact": True,
                "h2c_sha256": H2C_SHA, "tx_sha256": TX_SHA, "bench_sha256": BENCH_SHA,
                "candidate_sha256": digest(source), "driver_sha256": digest(Path(__file__).with_name("test_h2c_count.py").read_bytes()),
                "shape_discarded": 2, "pre_issue_revocations": 1}
    if (any(receipt.get(key) != value for key, value in expected.items()) or
            receipt.get("issued_requests", 0) < 40 or receipt.get("issued_competitor_beats", 0) < 1):
        raise ValueError("H2C counter receipt differs from the exact P2 sources and cycle proof")
    return source


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="pinned P2 H2C RTL source")
    parser.add_argument("output", type=Path, help="new source file")
    args = parser.parse_args()
    output = candidate(args.control.read_bytes())
    with args.output.open("xb") as writer:
        writer.write(output)
