#!/usr/bin/env python3
"""Register the P4 arbiter's codec write response before the bridge FIFO."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_writer_ingress import BUFFER, BUFFER_SHA


PARENT = "6520e879d0d4fcb47ea7f7584a0f99d85337fdde722a0c39bbcabe7dbc1f2406"
SOURCE = "prepared/native_dma/hawkeye_dma_bank_arbiter.sv"
CONTROL_SHA = "ae7d7200835d0ab0a49f8870a1ce87026db5587ce7326de12e4277edbf101d7f"
INSTANCE = "payload_dma|banks[0].arbitration|base_write_return"


def candidate(original):
    if digest(original) != CONTROL_SHA:
        raise ValueError("expected the active P4 DMA bank arbiter")
    source = replace(original.decode(), "    wire [255:0] base_read_data;", """    wire [255:0] base_read_data;
    wire base_write_in_ready, base_write_valid, base_write_empty;
    wire [1:0] base_write_status;
    wire [6:0] base_write_id;""")
    source = replace(source, "    wire accept_b = route_b && (returned_write ? upload_request.bready : base_request.bready);",
                     "    wire accept_b = route_b && (returned_write ? upload_request.bready : base_write_in_ready);")
    source = replace(source, "base_read_empty && read_count[0]", "base_read_empty && base_write_empty && read_count[0]")
    source = replace(source, "    always_comb begin\n        memory_request = '0;", """    // Retire the write-ID credit when its response is saved. The codec
    // bridge sees only the registered response and may stall independently.
    hawkeye_pr_read_buffer #(.WIDTH(9), .PARITY_STORAGE(1'b1)) base_write_return (
        .clk, .reset_n,
        .input_valid(route_b && !returned_write), .input_ready(base_write_in_ready),
        .input_payload({memory_response.bresp, write_ids[0][write_head[0]]}),
        .output_valid(base_write_valid), .output_ready(base_request.bready),
        .output_payload({base_write_status, base_write_id}), .empty(base_write_empty)
    );

    always_comb begin
        memory_request = '0;""")
    source = replace(source, """        if (route_b) begin
            if (returned_write) begin
                upload_response.bvalid = 1;
                upload_response.bresp = memory_response.bresp;
                upload_response.bid = write_ids[1][write_head[1]];
            end else begin
                base_response.bvalid = 1;
                base_response.bresp = memory_response.bresp;
                base_response.bid = write_ids[0][write_head[0]];
            end
        end""", """        base_response.bvalid = base_write_valid;
        base_response.bresp = base_write_status;
        base_response.bid = base_write_id;
        if (route_b && returned_write) begin
            upload_response.bvalid = 1;
            upload_response.bresp = memory_response.bresp;
            upload_response.bid = write_ids[1][write_head[1]];
        end""")
    return source.encode()


def stage_decks(control, output):
    decks = {name: checked_deck(control / name, PARENT) for name in ("fit-project", "model-project")}
    fit, fit_sources = decks["fit-project"]
    _, model_sources = decks["model-project"]
    if any(data != model_sources[name] for name, data in fit_sources.items() if name != f"{PROJECT}.qsf"):
        raise ValueError("the writer-ingress model and fit RTL differ")
    source = candidate(fit_sources[SOURCE])
    proof = json.loads((HERE / "registered-b-comparison.json").read_text())
    if digest(source) != proof["candidate_sha256"] or digest(fit_sources[BUFFER]) != proof["buffer_sha256"]:
        raise ValueError("the staged B-channel RTL differs from the directed regression")
    identity = {**fit["base_id_preimage"], "parent": PARENT, "p4_registered_b_sha256": digest(source)}
    print(write_decks(output, decks, {SOURCE: source}, identity))


def verify_elaboration(root, output, model):
    project = root / ("model-project" if model else "fit-project")
    prep = (project / "preparation.json").read_bytes()
    manifest = json.loads(prep)
    identity = manifest["base_id_preimage"]
    base = manifest["expected_base_id"]
    source_hash = digest((project / SOURCE).read_bytes())
    if (identity["parent"] != PARENT or identity["p4_registered_b_sha256"] != source_hash or
            manifest["direct_files"][SOURCE] != source_hash or digest((project / BUFFER).read_bytes()) != BUFFER_SHA or
            digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()) != base):
        raise ValueError("the registered write response differs from the P4 candidate identity")
    evidence = {"base_id": base, "source": SOURCE, "source_sha256": source_hash, "instance": INSTANCE}
    if model:
        replay = root / "board-top-replay"
        result = (replay / "result.json").read_bytes()
        summary = json.loads(result)
        if (summary["base_id"] != base or summary["candidate_preparation_sha256"] != digest(prep) or
                summary["frames"] != 12 or summary["fps_first_to_last"] <= 30 or summary["misses_50ms"] != 0):
            raise ValueError("the original-camera model differs from the registered B-channel candidate")
        hierarchy = "payload_dma__DOT__banks__BRA__0__KET____DOT__arbitration__DOT__base_write_return"
        fields = set()
        for header in (replay / "obj").glob("V*.h"):
            fields.update(re.findall(rf"\b\w*{hierarchy}__DOT__(\w+);", header.read_text()))
        required = {"occupied", "read_bank", "write_bank", "head", "spare"}
        if not required.issubset(fields):
            raise ValueError("the model did not elaborate the Bank A write-response buffer")
        evidence.update(registers=sorted(required), model_result_sha256=digest(result))
    else:
        report = (project / "output_files" / f"{PROJECT}.syn.rpt").read_bytes()
        entity = f"User Entity hawkeye_pr_read_buffer Instance: {INSTANCE}"
        if entity.encode() not in report or SOURCE.encode() not in report:
            raise ValueError("Quartus did not synthesize the Bank A write-response buffer")
        evidence["syn_report_sha256"] = digest(report)
    with output.open("x") as stream:
        stream.write(json.dumps(evidence, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("stage", "verify-model", "verify-synthesis"))
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.action == "stage":
        stage_decks(args.input, args.output)
    else:
        verify_elaboration(args.input, args.output, model=args.action == "verify-model")
