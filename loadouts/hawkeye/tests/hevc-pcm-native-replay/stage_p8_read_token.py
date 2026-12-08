#!/usr/bin/env python3
"""Hold each P8 Bank A owner's expected RLAST ahead of the returning RID."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path


BASE = "921bc26a6e6922ca9376fec07b70ab7474cfa5a02893db31edd4ea1ec6794105"
ARBITER = "prepared/native_dma/hawkeye_dma_bank_arbiter.sv"
ARBITER_SHA = "f59b07b9b1cc3ce1c25c210d5648c8631260953851a6a9b750fe5f6967aa9fb9"
MEMORY = "rtl/support/hawkeye_mem_pkg.sv"
MEMORY_SHA = "069d34a532383111947bbdee96b06bb2313985ee28408334896e6497d4b3c31f"
P4_BENCH_SHA = "8f198e20edc553db4da72573b9a9ca5192f79c445e702bbff134a7b00e123d76"


def digest(source):
    return sha256(source).hexdigest()


def replace(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one P8 source anchor: {old}")
    return source.replace(old, new)


def candidate(original: bytes) -> bytes:
    if digest(original) != ARBITER_SHA:
        raise ValueError("expected the exact P8 verify-response Bank A arbiter")
    source = replace(original.decode(), "    wire [1:0] read_room, write_room;",
                     "    logic [1:0] read_expect_last;\n    wire [1:0] read_accept, read_room, write_room;")
    source = replace(source, """    wire returned_read = memory_response.rid[0];
    wire returned_write = memory_response.bid[0];
    wire expected_last = read_remaining[returned_read][read_head[returned_read]] == 0;
    wire read_known = memory_response.rid[6:1] == 0 && read_count[returned_read] != 0 &&
                      memory_response.rlast == expected_last;
    wire write_known = memory_response.bid[6:1] == 0 && write_count[returned_write] != 0;
    wire route_r = reset_n && memory_response.rvalid && read_known;
    wire route_b = reset_n && memory_response.bvalid && write_known;
    wire accept_r = route_r && (returned_read ? download_request.rready : base_request.rready);
    wire accept_b = route_b && (returned_write ? upload_request.bready : base_request.bready);
    wire retire_r = accept_r && memory_response.rlast;""", """    wire returned_write = memory_response.bid[0];
    wire base_read_known = memory_response.rid == 7'd0 && read_count[0] != 0 &&
                           memory_response.rlast == read_expect_last[0];
    wire dma_read_known = memory_response.rid == 7'd1 && read_count[1] != 0 &&
                          memory_response.rlast == read_expect_last[1];
    wire read_known = base_read_known || dma_read_known;
    wire write_known = memory_response.bid[6:1] == 0 && write_count[returned_write] != 0;
    wire route_base_r = reset_n && memory_response.rvalid && base_read_known;
    wire route_dma_r = reset_n && memory_response.rvalid && dma_read_known;
    wire route_b = reset_n && memory_response.bvalid && write_known;
    assign read_accept = {route_dma_r && download_request.rready, route_base_r && base_request.rready};
    wire accept_b = route_b && (returned_write ? upload_request.bready : base_request.bready);""")
    source = replace(source, "memory_request.rready = accept_r;", "memory_request.rready = |read_accept;")
    source = replace(source, """        if (route_r) begin
            if (returned_read) begin
                download_response.rvalid = 1;
                download_response.rlast = memory_response.rlast;
                download_response.rresp = memory_response.rresp;
                download_response.rid = read_ids[1][read_head[1]];
                download_response.rdata = memory_response.rdata;
            end else begin
                base_response.rvalid = 1;
                base_response.rlast = memory_response.rlast;
                base_response.rresp = memory_response.rresp;
                base_response.rid = read_ids[0][read_head[0]];
                base_response.rdata = memory_response.rdata;
            end
        end""", """        if (route_dma_r) begin
            download_response.rvalid = 1;
            download_response.rlast = memory_response.rlast;
            download_response.rresp = memory_response.rresp;
            download_response.rid = read_ids[1][read_head[1]];
            download_response.rdata = memory_response.rdata;
        end
        if (route_base_r) begin
            base_response.rvalid = 1;
            base_response.rlast = memory_response.rlast;
            base_response.rresp = memory_response.rresp;
            base_response.rid = read_ids[0][read_head[0]];
            base_response.rdata = memory_response.rdata;
        end""")
    for old, new in (
        ("        wire dequeue_read = retire_r && returned_read == 1'(client);",
         "        wire dequeue_read = read_accept[client] && memory_response.rlast;"),
        ("        wire advance_beat = accept_r && !memory_response.rlast && returned_read == 1'(client);",
         """        wire advance_beat = read_accept[client] && !memory_response.rlast;
        wire [READ_INDEX-1:0] next_read_head = read_head[client] == READ_INDEX'(READ_DEPTH-1)
                                           ? '0 : read_head[client] + 1'b1;"""),
        ("                read_count[client] <= 0;",
         "                read_count[client] <= 0;\n                read_expect_last[client] <= 0;"),
        ("""                if (dequeue_read)
                    read_head[client] <= read_head[client] == READ_INDEX'(READ_DEPTH-1) ? '0 : read_head[client] + 1'b1;""",
         """                if (dequeue_read)
                    read_head[client] <= next_read_head;
                // Replace the only token from the same-cycle AR. Otherwise a
                // retiring burst moves to the next queued token for this owner.
                if (enqueue_read && (read_count[client] == 0 || (dequeue_read && read_count[client] == 1)))
                    read_expect_last[client] <= selected_arlen == 0;
                else if (dequeue_read && read_count[client] != 1)
                    read_expect_last[client] <= read_remaining[client][next_read_head] == 0;
                else if (advance_beat)
                    read_expect_last[client] <= read_remaining[client][read_head[client]] == 1;"""),
    ):
        source = replace(source, old, new)
    return source.encode()


def checked_candidate(original: bytes, receipt_path: Path) -> bytes:
    rewritten = candidate(original)
    receipt = json.loads(receipt_path.read_text())
    expected = {"schema": 1, "base_id": BASE, "physical_hardware": False, "cycle_exact": True,
                "control_sha256": ARBITER_SHA, "memory_sha256": MEMORY_SHA, "p4_bench_sha256": P4_BENCH_SHA,
                "candidate_sha256": digest(rewritten),
                "driver_sha256": digest(Path(__file__).with_name("test_p8_read_token.py").read_bytes())}
    metrics = receipt.get("depths", {})
    if (any(receipt.get(name) != value for name, value in expected.items()) or set(metrics) != {"3", "16"} or
            any(observed["checked_cycles"] < 256 or observed["faults"] != 5 or
                observed["replacements"] != 8 or observed["concurrent_read_write_returns"] != 2
                for observed in metrics.values())):
        raise ValueError("P8 read-token receipt differs from the exact source or directed cases")
    return rewritten


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="exact P8 Bank A arbiter source")
    parser.add_argument("output", type=Path, help="fresh transformed RTL path")
    args = parser.parse_args()
    result = candidate(args.control.read_bytes())
    with args.output.open("xb") as file:
        file.write(result)
