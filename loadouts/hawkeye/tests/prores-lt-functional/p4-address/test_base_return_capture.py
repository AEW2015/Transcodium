#!/usr/bin/env python3
"""Check P4 base response storage with valid confined to occupancy control."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil

from stage import replace
from stage_c2h_ar import HERE, checked_deck, digest
from stage_read_token import ARBITER, BENCH, BUFFER, MEMORY, simulate
from stage_verify_compare import PARENT


RTL_HASHES = {
    ARBITER: "d064507832013533e2c065b084aa7f4c0837bbb18087b5defa75886a20ebec05",
    BUFFER: "a43deafa84da294cf0899a0bfb683982504068248a13851594524e4ae983cd38",
}
RECEIPT = HERE / "base-return-capture-comparison.json"


def sources_and_proof(sources):
    if any(digest(sources[name]) != expected for name, expected in RTL_HASHES.items()):
        raise ValueError("expected the exact P4 response FIFO and arbiter")
    arbiter = replace(sources[ARBITER].decode(), "hawkeye_pr_read_buffer base_read_return (",
                      "hawkeye_pr_read_buffer #(.CAPTURE_IDLE_DATA(1'b1)) base_read_return (")
    buffer = replace(sources[BUFFER].decode(), "parameter bit PARITY_STORAGE = 1'b0",
                      "parameter bit PARITY_STORAGE = 1'b0,\n    parameter bit CAPTURE_IDLE_DATA = 1'b0")
    buffer = replace(buffer, "        end else begin\n            if (push && (empty || pop))", """        end else if (CAPTURE_IDLE_DATA) begin
            // Empty banks can sample data independently of the producer's
            // ownership and valid bits. Occupancy still uses the real push.
            if (input_ready && (empty || pop))
                head <= input_payload;
            else if (pop && occupied == 2)
                head <= spare;
            if (input_ready && !empty && !pop)
                spare <= input_payload;
        end else begin
            if (push && (empty || pop))""")
    changes = {ARBITER: arbiter.encode(), BUFFER: buffer.encode()}
    proof = {"control_sha256": {**RTL_HASHES, MEMORY: digest(sources[MEMORY])},
             "candidate_sha256": {name: digest(data) for name, data in changes.items()},
             "testbench_sha256": digest(testbench())}
    return changes, proof


def testbench():
    source = replace(BENCH.read_text(), "    always @(posedge clk) begin", """    function automatic mem_response_t visible_base(input mem_response_t response);
        if (!response.rvalid)
            {response.rlast, response.rresp, response.rid, response.rdata} = '0;
        return response;
    endfunction

    always @(posedge clk) begin""")
    source = replace(source, "{memory_request, base_response, upload_response, download_response,",
                     "{memory_request, visible_base(base_response), upload_response, download_response,")
    source = replace(source, "{reference_request, reference_base, reference_upload, reference_download,",
                     "{reference_request, visible_base(reference_base), reference_upload, reference_download,")
    source = replace(source, "        issue(1, 7'h7e, 8'hff);", """        // Fill both base entries, stall the third DDR beat, and then drain.
        issue(0, 7'h36, 2);
        base_request.rready = 0;
        for (int beat = 0; beat < 2; beat++) begin
            start_r(0, 0);
            #1;
            if (!memory_request.rready) $fatal(1, "base return did not reserve both slots");
            step();
            beats++;
        end
        start_r(0, 1);
        #1;
        if (memory_request.rready) $fatal(1, "full base return accepted a third beat");
        repeat (4) step();
        base_request.rready = 1;
        step();
        #1;
        if (!memory_request.rready) $fatal(1, "base return failed to release its spare slot");
        step();
        beats++;
        memory_response.rvalid = 0;
        repeat (3) step();
        #1;
        if (!idle || protocol_fault) $fatal(1, "backpressured base read failed to drain");

        issue(1, 7'h7e, 8'hff);""")
    return source.encode()


def compare(control, output, verilator):
    _, sources = checked_deck(control, PARENT)
    changes, proof = sources_and_proof(sources)
    output.mkdir()
    reference = output / "reference_arbiter.sv"
    reference.write_text(replace(sources[ARBITER].decode(), "module hawkeye_dma_bank_arbiter #(",
                                 "module hawkeye_dma_bank_arbiter_control #("))
    rtl = []
    for name, data in changes.items():
        path = output / Path(name).name
        path.write_bytes(data)
        rtl.append(path)
    bench = output / BENCH.name
    bench.write_bytes(testbench())
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    observed = {}
    for depth in (1, 3, 16):
        observed[f"depth_{depth}"] = simulate(tool, environment, output / f"depth-{depth}", bench,
                                                [f"-GREAD_DEPTH={depth}"],
                                                [control / MEMORY, reference, *rtl], "P4_READ_TOKEN_PASS ")
    result = {"scope": "P4 base read response cycle comparison including full FIFO and backpressure",
              "base_id": PARENT, "hardware_run": False, **proof, "observed": observed}
    target = output / RECEIPT.name
    target.write_text(json.dumps(result, indent=2) + "\n")
    if RECEIPT.exists() and json.loads(RECEIPT.read_text()) != result:
        raise ValueError("the base read response comparison differs from the checked receipt")
    print(target)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    compare(args.control.resolve(), args.output.resolve(), args.verilator)
