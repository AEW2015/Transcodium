#!/usr/bin/env python3
"""Isolate the P4 row writer's ready signal with an existing elastic buffer."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks


WRITER = "codec-rtl/prores_half_nv12_bank2b.sv"
BUFFER = "prepared/emif/hawkeye_pr_read_buffer.sv"
WRITER_SHA = "dec80ace67121b47711bf6e7ee61af2e427ec84a16431b41088cb1c870232c78"
BUFFER_SHA = "a43deafa84da294cf0899a0bfb683982504068248a13851594524e4ae983cd38"
DMA_BASE = "2698cd37c191b6c9629cd036c4eabad11be4de063396acee5f11c22cd409d82e"
INGRESS = "codec_region|codec|stage|source|source|packet|writer|write_ingress"


def candidate(writer):
    if digest(writer) != WRITER_SHA:
        raise ValueError("expected the exact fused P4 scaler writer")
    source = replace(writer.decode(), "    logic input_uv, input_legal;", """    logic ingress_ready, ingress_valid, ingress_take, ingress_empty, collecting;
    logic [23:0] ingress_offset;
    logic [3:0] ingress_count;
    logic [31:0] ingress_data;
    logic [2:0] ingress_row;
    logic input_uv, input_legal;
    assign collecting = !rst && state == FILL && !decode_done_valid;
    assign ingress_take = !rst && state == FILL && (!stage_valid || stage_advance);
    // The registered free space is the only backpressure from the row writer
    // to the upstream scaler. A pending decode completion waits for both stages.
    hawkeye_pr_read_buffer #(.WIDTH(63), .PARITY_STORAGE(1'b1)) write_ingress (
        .clk, .reset_n(!rst), .input_valid(write_valid && collecting), .input_ready(ingress_ready),
        .input_payload({write_offset, write_count, write_data, write_row}),
        .output_valid(ingress_valid), .output_ready(ingress_take),
        .output_payload({ingress_offset, ingress_count, ingress_data, ingress_row}), .empty(ingress_empty)
    );""")
    source = replace(source, """    assign input_uv = write_offset >= 24'(UV_BASE);
    assign input_legal = input_uv ? write_count == 2 && write_row[0] == 0 &&
                         {1'b0,write_offset} + 25'd1920 < 25'(FRAME_BYTES) :
                         write_count == 4 && write_row[1:0] == 0 &&
                         {1'b0,write_offset} + 25'd5760 < 25'(UV_BASE);""", """    assign input_uv = ingress_offset >= 24'(UV_BASE);
    assign input_legal = input_uv ? ingress_count == 2 && ingress_row[0] == 0 &&
                         {1'b0,ingress_offset} + 25'd1920 < 25'(FRAME_BYTES) :
                         ingress_count == 4 && ingress_row[1:0] == 0 &&
                         {1'b0,ingress_offset} + 25'd5760 < 25'(UV_BASE);""")
    source = replace(source, "    assign decode_done_ready = !rst && state == FILL && !stage_valid;",
                     "    assign decode_done_ready = !rst && state == FILL && ingress_empty && !stage_valid;")
    source = replace(source, "    assign write_ready = !rst && state == FILL && (!stage_valid || stage_advance) && !decode_done_valid;",
                     "    assign write_ready = collecting && ingress_ready;")
    source = replace(source, """            if (write_valid && write_ready) begin
                stage_valid <= 1;
                stage_legal <= input_legal;
                stage_row <= write_row;
                stage_uv <= input_uv;
                stage_lane <= write_offset[4:0];
                stage_line <= LINE_BITS'(write_offset >> 5);
                stage_data <= write_data;""", """            if (ingress_valid && ingress_take) begin
                stage_valid <= 1;
                stage_legal <= input_legal;
                stage_row <= ingress_row;
                stage_uv <= input_uv;
                stage_lane <= ingress_offset[4:0];
                stage_line <= LINE_BITS'(ingress_offset >> 5);
                stage_data <= ingress_data;""")
    return source.encode()


def stage_decks(control, output):
    decks = {name: checked_deck(control / name, DMA_BASE) for name in ("fit-project", "model-project")}
    fit, fit_sources = decks["fit-project"]
    _, model_sources = decks["model-project"]
    if any(data != model_sources[name] for name, data in fit_sources.items() if name != f"{PROJECT}.qsf"):
        raise ValueError("DMA command model and fit RTL differ")
    writer = candidate(fit_sources[WRITER])
    proof = json.loads((HERE / "writer-ingress-comparison.json").read_text())
    if digest(writer) != proof["candidate_sha256"] or digest(fit_sources[BUFFER]) != proof["buffer_sha256"]:
        raise ValueError("the staged writer or buffer differs from the directed regression")
    identity = {**fit["base_id_preimage"], "parent": DMA_BASE, "p4_writer_ingress_sha256": digest(writer)}
    print(write_decks(output, decks, {WRITER: writer}, identity))


def verify_elaboration(root, output, model):
    project = root / ("model-project" if model else "fit-project")
    preparation = (project / "preparation.json").read_bytes()
    manifest = json.loads(preparation)
    identity = manifest["base_id_preimage"]
    base_id = manifest["expected_base_id"]
    source_hash = digest((project / WRITER).read_bytes())
    if (identity["parent"] != DMA_BASE or identity["p4_writer_ingress_sha256"] != source_hash or
            manifest["direct_files"][WRITER] != source_hash or digest((project / BUFFER).read_bytes()) != BUFFER_SHA or
            digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()) != base_id):
        raise ValueError("the writer ingress sources differ from the P4 candidate identity")
    evidence = {"base_id": base_id, "source": WRITER, "source_sha256": source_hash,
                "buffer_source": BUFFER, "buffer_source_sha256": BUFFER_SHA, "instance": INGRESS}
    if model:
        replay = root / "board-top-replay"
        receipt = (replay / "result.json").read_bytes()
        result = json.loads(receipt)
        if (result["base_id"] != base_id or result["candidate_preparation_sha256"] != digest(preparation) or
                result["frames"] != 12 or result["fps_first_to_last"] <= 30 or result["misses_50ms"] != 0):
            raise ValueError("the original-camera replay differs from the writer-ingress candidate")
        hierarchy = INGRESS.replace("|", "__DOT__")
        fields = set()
        for header in (replay / "obj").glob("V*.h"):
            fields.update(re.findall(rf"\b\w*{hierarchy}__DOT__(\w+);", header.read_text()))
        required = {"occupied", "read_bank", "write_bank", "head", "spare"}
        if not required.issubset(fields):
            raise ValueError("the original-camera model did not elaborate the two-entry writer ingress")
        evidence.update(registers=sorted(required), model_result_sha256=digest(receipt))
    else:
        report = (project / "output_files" / f"{PROJECT}.syn.rpt").read_bytes()
        entity = f"User Entity hawkeye_pr_read_buffer Instance: {INGRESS}"
        if entity.encode() not in report or WRITER.encode() not in report:
            raise ValueError("Quartus did not synthesize the staged writer ingress instance")
        evidence["syn_report_sha256"] = digest(report)
    with output.open("x") as stream:
        stream.write(json.dumps(evidence, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("source", "stage", "verify-model", "verify-synthesis"))
    parser.add_argument("input", type=Path, help="original RTL source, or the relevant P4 candidate root")
    parser.add_argument("output", type=Path, help="new source file, candidate root or verification JSON")
    args = parser.parse_args()
    if args.action == "source":
        with args.output.open("xb") as stream:
            stream.write(candidate(args.input.read_bytes()))
    elif args.action == "stage":
        stage_decks(args.input, args.output)
    else:
        verify_elaboration(args.input, args.output, model=args.action == "verify-model")
