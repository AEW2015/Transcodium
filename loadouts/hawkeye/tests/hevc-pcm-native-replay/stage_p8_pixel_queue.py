#!/usr/bin/env python3
"""Buffer the P8 33-bit reader token before the pixel clock-crossing FIFO."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_p8_read_token import BASE, digest, replace


WRAPPER = "codec-rtl/prores_memory_pcm.sv"
FIFO = "codec-rtl/native_stream_async_fifo.sv"
BUFFER = "prepared/emif/hawkeye_pr_read_buffer.sv"
PINS = {WRAPPER: "14de081d3e10a4904a37e811a115323d0b930e2f0a794c1229486b6168d0bf23",
        FIFO: "f5c13940d178fc9e2124dd35efb27c91480c8931fdd96efd1bc736e45fe56910",
        BUFFER: "762f99ac74caebded16d36c476eb09c80dd09993378a2e2f0430eec59d549bb7"}
PIXELS = "    native_stream_async_fifo #(.WIDTH(33), .DEPTH(128)) pixels ("
STAGE = """    logic pixel_queue_valid, pixel_queue_ready;
    logic [32:0] pixel_queue_input;
    // Keep the reader RAM-to-fabric mux outside the asynchronous FIFO write path.
    hawkeye_pr_read_buffer #(.WIDTH(33)) stage_pixel_data (
        .clk(memory_clk), .reset_n(!memory_rst), .input_valid(write_pixel), .input_ready(write_ready),
        .input_payload({write_last, write_value}), .output_valid(pixel_queue_valid), .output_ready(pixel_queue_ready),
        .output_payload(pixel_queue_input), .empty());
"""


def candidate(sources: dict[str, bytes]) -> bytes:
    if any(digest(sources[path]) != pin for path, pin in PINS.items()):
        raise ValueError("expected the exact P8 pixel producer, clock crossing and shared elastic buffer")
    source = replace(sources[WRAPPER].decode(), PIXELS, STAGE + PIXELS)
    return replace(source, ".w_clk(memory_clk), .w_reset_n(!memory_rst), .w_valid(write_pixel), .w_ready(write_ready),\n"
                   "        .w_data({write_last, write_value}),",
                   ".w_clk(memory_clk), .w_reset_n(!memory_rst), .w_valid(pixel_queue_valid), .w_ready(pixel_queue_ready),\n"
                   "        .w_data(pixel_queue_input),").encode()


def checked_candidate(sources: dict[str, bytes], proof: Path) -> bytes:
    updated = candidate(sources)
    evidence = json.loads(proof.read_text())
    here = Path(__file__).resolve().parent
    expected = {"schema": 1, "base_id": BASE, "physical_hardware": False, "parent_sources_sha256": PINS,
                "candidate_sha256": digest(updated), "testbench_sha256": digest((here / "p8_pixel_queue_tb.sv").read_bytes()),
                "driver_sha256": digest((here / "test_p8_pixel_queue.py").read_bytes()),
                "exact_closed_frame_tokens": 496, "exact_failed_prefix_tokens": 73, "candidate_reset_discard": 130,
                "direct_reset_discard": 128}
    if any(evidence.get(key) != value for key, value in expected.items()) or evidence.get("held_output_cycles", 0) < 10:
        raise ValueError("pixel queue proof differs from the exact P8 boundary and expected fault, stall or reset cases")
    return updated


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="P8 verify-response source project")
    parser.add_argument("output", type=Path, help="fresh RTL source file")
    args = parser.parse_args()
    output = candidate({path: (args.control / path).read_bytes() for path in PINS})
    with args.output.open("xb") as stream:
        stream.write(output)
