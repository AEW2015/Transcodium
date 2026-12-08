#!/usr/bin/env python3
"""Stage a registered memory-side C2H read command for the active P4 deck."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re

from stage import replace


HERE = Path(__file__).resolve().parent
SOURCE = "prepared/native_dma/hawkeye_c2h_burst_read_cdc.sv"
H2C_SOURCE = "prepared/native_dma/hawkeye_dma_h2c.sv"
PROJECT = "hawkeye_prores_av1_fit"
PARENT = "7a7e4f4b4a17d5bff4c375f989cbaf43cfcd45b74514bf9707d176216141be2b"
CONTROL_SHA = "e5ad3468c7137212a869f3697db2d2daa6af61f86cfbdf80d092670359d90c87"
H2C_CONTROL_SHA = "3613651aeadc004aa737938ca6c941e6b1a1c43906c0e2a78ea373f6b87b8b64"
INSTANCE = "payload_dma|bulk_download|crossing[0].read_cdc"
H2C_INSTANCE = "payload_dma|bulk_upload|upload"


def digest(data):
    return sha256(data).hexdigest()


def candidate(original):
    if digest(original) != CONTROL_SHA:
        raise ValueError("expected the exact eight-beat P4 C2H read CDC source")
    source = original.decode()
    source = replace(source, "    logic core_uncertain, mem_uncertain, mem_ar_locked;\n"
                     "    wire ar_offer, ar_queue_ready, ar_queued, ar_take;", """    logic core_uncertain, mem_uncertain;
    logic descriptor_pending, mem_ar_valid;
    logic [63:0] held_address;
    logic [7:0] held_length;
    logic [6:0] held_id;
    wire ar_offer, ar_queue_ready, ar_queued, ar_stage, ar_take;""")
    source = replace(source, "    wire [3:0] request_beats = {1'b0, mem_length[2:0]} + 4'd1;",
                     "    wire [3:0] request_beats = {1'b0, held_length[2:0]} + 4'd1;")
    source = replace(source, "    assign ar_take = mem_request.arvalid && mem_response.arready;",
                     "    assign ar_stage = ar_queued && !descriptor_pending && !mem_uncertain;\n"
                     "    assign ar_take = mem_ar_valid && mem_response.arready;")
    source = replace(source, ".r_valid(ar_queued), .r_ready(ar_take)", ".r_valid(ar_queued), .r_ready(ar_stage)")
    source = replace(source, "        // Reserve return capacity for the complete burst before issuing AR.\n"
                     "        // With no prior memory-side debt, this credit cannot retreat while AR stalls.\n"
                     "        mem_request.arvalid = ar_queued && (mem_ar_locked ||\n"
                     "                              (!mem_uncertain && !mem_response.rvalid && mem_remaining == 0 &&\n"
                     "                               response_credits >= request_beats));\n"
                     "        {mem_request.araddr, mem_request.arlen, mem_request.arid} = {mem_address, mem_length, mem_arid};",
                     "        mem_request.arvalid = mem_ar_valid;\n"
                     "        {mem_request.araddr, mem_request.arlen, mem_request.arid} = {held_address, held_length, held_id};")
    source = replace(source, "            mem_ar_locked <= 0;\n"
                     "        end else begin\n"
                     "            if (ar_take) begin\n"
                     "                mem_ar_locked <= 0;\n"
                     "                mem_remaining <= request_beats;\n"
                     "                mem_id <= mem_arid;\n"
                     "            end else if (mem_request.arvalid) begin\n"
                     "                mem_ar_locked <= 1;\n"
                     "            end", """            descriptor_pending <= 0;
            mem_ar_valid <= 0;
        end else begin
            if (ar_stage) begin
                {held_address, held_length, held_id} <= {mem_address, mem_length, mem_arid};
                descriptor_pending <= 1;
            end
            // Admit a complete burst before presenting it to the shared arbiter.
            // A presented address remains stable until the arbiter accepts it.
            if (descriptor_pending && !mem_ar_valid && !mem_uncertain && !mem_response.rvalid &&
                mem_remaining == 0 && response_credits >= request_beats)
                mem_ar_valid <= 1;
            if (ar_take) begin
                descriptor_pending <= 0;
                mem_ar_valid <= 0;
                mem_remaining <= request_beats;
                mem_id <= held_id;
            end""")
    return source.encode()


def h2c_candidate(original):
    if digest(original) != H2C_CONTROL_SHA:
        raise ValueError("expected the exact 256-byte P4 H2C command source")
    source = original.decode()
    source = replace(source, "    wire [4:0] request_halves = request_bytes[8:4];\n", "")
    source = replace(source, "    wire [4:0] remaining_halves = request_halves - received_halves;",
                     "    // Validate completions against the size captured when the read issued.\n"
                     "    wire [4:0] issued_request_halves = {issued_request_lines, 1'b0};\n"
                     "    wire [4:0] remaining_halves = issued_request_halves - received_halves;")
    source = replace(source, "if (new_halves == request_halves)", "if (new_halves == issued_request_halves)")
    return source.encode()


def checked_deck(project, expected_base=PARENT):
    manifest = json.loads((project / "preparation.json").read_text())
    if manifest["expected_base_id"] != expected_base or manifest["boot_persona_id"] != 4:
        raise ValueError("expected the source-pinned P4 control")
    sources = {}
    for name, expected in manifest["direct_files"].items():
        data = (project / name).read_bytes()
        if name == f"{PROJECT}.qsf" and digest(data) != expected:
            data = b"".join(line for line in data.splitlines(keepends=True)
                            if not line.startswith(b"set_global_assignment -name LAST_QUARTUS_VERSION "))
        if digest(data) != expected:
            raise ValueError(f"source differs from the sealed packed-address deck: {name}")
        sources[name] = data
    return manifest, sources


def write_decks(output, decks, changes, identity):
    base_id = digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode())
    predecessor = identity["parent"]
    output.mkdir()
    for project, (manifest, sources) in decks.items():
        root = output / project
        top = f"{PROJECT}.sv"
        sources.update(changes)
        sources[top] = replace(sources[top].decode(), predecessor, base_id).encode()
        for name, data in sources.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        manifest.update(expected_base_id=base_id, predecessor_base_id=predecessor, base_id_preimage=identity,
                        direct_files={name: digest(data) for name, data in sources.items()})
        (root / "preparation.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return base_id


def stage_decks(control, output, *, h2c_issued_length=False):
    fit, fit_sources = checked_deck(control / "fit-project")
    model, model_sources = checked_deck(control / "model-project")
    if any(data != model_sources[name] for name, data in fit_sources.items() if name != f"{PROJECT}.qsf"):
        raise ValueError("packed-address model and fit RTL differ")
    changes = {SOURCE: candidate(fit_sources[SOURCE])}
    proof = json.loads((HERE / "c2h-ar-comparison.json").read_text())
    if digest(changes[SOURCE]) != proof["candidate_sha256"]:
        raise ValueError("the staged C2H command differs from the directed regression")
    identity = {"parent": PARENT, "p4_c2h_registered_ar_sha256": digest(changes[SOURCE]),
                "p4_packed_registered_address_sha256": fit["base_id_preimage"]["p4_packed_registered_address_sha256"],
                "quartus_qsf_sha256": fit["direct_files"][f"{PROJECT}.qsf"]}
    if h2c_issued_length:
        changes[H2C_SOURCE] = h2c_candidate(fit_sources[H2C_SOURCE])
        source_hash = digest(changes[H2C_SOURCE])
        proof = json.loads((HERE / "h2c-issued-length-comparison.json").read_text())
        if source_hash != proof["candidate_sha256"]:
            raise ValueError("the staged H2C validation differs from the directed regression")
        identity["p4_h2c_issued_length_sha256"] = source_hash
    decks = {"fit-project": (fit, fit_sources), "model-project": (model, model_sources)}
    print(write_decks(output, decks, changes, identity))


def verify_elaboration(root, output, model):
    project = root / ("model-project" if model else "fit-project")
    preparation = (project / "preparation.json").read_bytes()
    manifest = json.loads(preparation)
    source_hash = digest((project / SOURCE).read_bytes())
    identity = manifest["base_id_preimage"]
    base_id = manifest["expected_base_id"]
    if (identity["parent"] != manifest["predecessor_base_id"] or identity["p4_c2h_registered_ar_sha256"] != source_hash or
            manifest["direct_files"][SOURCE] != source_hash or
            digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()) != base_id):
        raise ValueError("C2H command source must match the staged board image identity")
    evidence = {"base_id": base_id, "source": SOURCE, "source_sha256": source_hash, "instance": INSTANCE}
    if "p4_h2c_issued_length_sha256" in identity:
        h2c_hash = digest((project / H2C_SOURCE).read_bytes())
        if h2c_hash != identity["p4_h2c_issued_length_sha256"] or h2c_hash != manifest["direct_files"][H2C_SOURCE]:
            raise ValueError("H2C completion validation differs from the C2H+H2C candidate identity")
        evidence.update(h2c_source=H2C_SOURCE, h2c_source_sha256=h2c_hash, h2c_instance=H2C_INSTANCE)
    if model:
        replay = root / "board-top-replay"
        receipt = (replay / "result.json").read_bytes()
        result = json.loads(receipt)
        if (result["base_id"] != base_id or result["candidate_preparation_sha256"] != digest(preparation) or
                result["frames"] != 12 or result["fps_first_to_last"] <= 30 or result["misses_50ms"] != 0):
            raise ValueError("the original-camera replay differs from the C2H candidate")
        hierarchy = "payload_dma__DOT__bulk_download__DOT__crossing__BRA__0__KET____DOT__read_cdc"
        declarations = "\n".join(header.read_text() for header in (replay / "obj").glob("V*.h"))
        names = set(re.findall(rf"\b\w*{hierarchy}__DOT__(\w+);", declarations))
        required = {"descriptor_pending", "mem_ar_valid", "held_address", "held_length", "held_id"}
        if not required.issubset(names):
            raise ValueError("the original-camera model did not elaborate the C2H command registers")
        if "h2c_source" in evidence:
            h2c = H2C_INSTANCE.replace("|", "__DOT__")
            if not re.search(rf"\b\w*{h2c}__DOT__issued_request_halves;", declarations):
                raise ValueError("the original-camera model did not elaborate the H2C issued completion size")
            evidence["h2c_elaborated_field"] = "issued_request_halves"
        evidence.update(address_registers=sorted(required), model_result_sha256=digest(receipt))
    else:
        report = (project / "output_files" / f"{PROJECT}.syn.rpt").read_bytes()
        entity = f"User Entity hawkeye_c2h_burst_read_cdc Instance: {INSTANCE}"
        if entity.encode() not in report or SOURCE.encode() not in report:
            raise ValueError("Quartus did not synthesize the staged C2H read CDC source and instance")
        if "h2c_source" in evidence and (f"User Entity hawkeye_dma_h2c Instance: {H2C_INSTANCE}".encode() not in report or
                                        H2C_SOURCE.encode() not in report):
            raise ValueError("Quartus did not synthesize the staged H2C source and instance")
        evidence["syn_report_sha256"] = digest(report)
    with output.open("x") as stream:
        stream.write(json.dumps(evidence, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("stage", "verify-model", "verify-synthesis"))
    parser.add_argument("candidate", type=Path, help="the packed-address control for stage, or the C2H candidate for verification")
    parser.add_argument("output", type=Path, help="a new candidate root for stage, or a new evidence JSON for verification")
    parser.add_argument("--h2c-issued-length", action="store_true", help="also stage the verified H2C completion-length change")
    args = parser.parse_args()
    if args.action == "stage":
        stage_decks(args.candidate, args.output, h2c_issued_length=args.h2c_issued_length)
    else:
        verify_elaboration(args.candidate, args.output, model=args.action == "verify-model")
