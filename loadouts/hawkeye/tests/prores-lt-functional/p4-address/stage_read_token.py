#!/usr/bin/env python3
"""Stage and check the P4 arbiter's predecoded RLAST token."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_upload_issue import ARBITER, BUFFER, FIFO, MEMORY, SOURCE as UPLOAD_CDC


PARENT = "45b91c981f58044f067536d96d85ced8110e5bc8e91ce3efecfbc5506e7953c8"
CONTROL_SHA = "a5711d56dd56414d631f47b0864b29b638a65797d2b89bf948c0ed80b320ecfe"
BENCH = HERE / "read_token_tb.sv"
UPLOAD_BENCH = HERE / "upload_issue_tb.sv"
RECEIPT = HERE / "read-token-comparison.json"


def candidate(original):
    if digest(original) != CONTROL_SHA:
        raise ValueError("expected the exact P4 Bank A arbiter")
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
    wire accept_r = route_r && (returned_read ? download_request.rready : base_read_in_ready);
    wire accept_b = route_b && (returned_write ? upload_request.bready : base_write_in_ready);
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
    assign read_accept = {route_dma_r && download_request.rready, route_base_r && base_read_in_ready};
    wire accept_b = route_b && (returned_write ? upload_request.bready : base_write_in_ready);""")
    source = replace(source, ".input_valid(route_r && !returned_read)", ".input_valid(route_base_r)")
    source = replace(source, "memory_request.rready = accept_r;", "memory_request.rready = |read_accept;")
    source = replace(source, "if (route_r && returned_read)", "if (route_dma_r)")
    source = replace(source, "        wire dequeue_read = retire_r && returned_read == 1'(client);",
                     "        wire dequeue_read = read_accept[client] && memory_response.rlast;")
    source = replace(source, "        wire advance_beat = accept_r && !memory_response.rlast && returned_read == 1'(client);",
                     """        wire advance_beat = read_accept[client] && !memory_response.rlast;
        wire [READ_INDEX-1:0] next_read_head = read_head[client] == READ_INDEX'(READ_DEPTH-1)
                                           ? '0 : read_head[client] + 1'b1;""")
    source = replace(source, "                read_count[client] <= 0;",
                     "                read_count[client] <= 0;\n                read_expect_last[client] <= 0;")
    source = replace(source, """                if (dequeue_read)
                    read_head[client] <= read_head[client] == READ_INDEX'(READ_DEPTH-1) ? '0 : read_head[client] + 1'b1;""",
                     """                if (dequeue_read)
                    read_head[client] <= next_read_head;
                // Keep the current token decoded before the incoming RID arrives.
                // An empty queue or a last-token replacement gets its value from AR.
                if (enqueue_read && (read_count[client] == 0 || (dequeue_read && read_count[client] == 1)))
                    read_expect_last[client] <= selected_arlen == 0;
                else if (dequeue_read && read_count[client] != 1)
                    read_expect_last[client] <= read_remaining[client][next_read_head] == 0;
                else if (advance_beat)
                    read_expect_last[client] <= read_remaining[client][read_head[client]] == 1;""")
    return source.encode()


def source_evidence(sources):
    return {name: digest(sources[name]) for name in (ARBITER, BUFFER, FIFO, MEMORY, UPLOAD_CDC)}


def stage(control, output):
    decks = {name: checked_deck(control / name, PARENT) for name in ("fit-project", "model-project")}
    fit, fit_sources = decks["fit-project"]
    _, model_sources = decks["model-project"]
    if any(data != model_sources[name] for name, data in fit_sources.items() if name != f"{PROJECT}.qsf"):
        raise ValueError("P4 model and fit sources differ")
    updated = candidate(fit_sources[ARBITER])
    proof = json.loads(RECEIPT.read_text())
    if (proof["sources"] != source_evidence(fit_sources) or proof["candidate_sha256"] != digest(updated) or
            proof["benches"] != {path.name: digest(path.read_bytes()) for path in (BENCH, UPLOAD_BENCH)}):
        raise ValueError("P4 read token stage differs from the directed regression")
    identity = {**fit["base_id_preimage"], "parent": PARENT, "p4_read_token_sha256": digest(updated)}
    print(write_decks(output, decks, {ARBITER: updated}, identity))


def simulate(tool, environment, directory, bench, options, sources, marker):
    directory.mkdir(parents=True)
    obj = directory / "obj"
    with (directory / "build.log").open("w") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "-Wno-TIMESCALEMOD",
                        "--top-module", bench.stem, "--Mdir", obj, *options, *sources, bench],
                       env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    run = subprocess.run([obj / f"V{bench.stem}"], cwd=directory, text=True, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, timeout=30)
    (directory / "run.log").write_text(run.stdout)
    run.check_returncode()
    end = [line for line in run.stdout.splitlines() if line.startswith(marker)]
    if len(end) != 1:
        raise ValueError(f"{directory.name} did not complete the directed regression")
    return end[0]


def compare(control, output, verilator):
    _, sources = checked_deck(control, PARENT)
    updated = candidate(sources[ARBITER])
    output.mkdir()
    retimed = output / Path(ARBITER).name
    retimed.write_bytes(updated)
    reference = output / "hawkeye_dma_bank_arbiter_control.sv"
    reference.write_text(replace(sources[ARBITER].decode(), "module hawkeye_dma_bank_arbiter #(",
                                 "module hawkeye_dma_bank_arbiter_control #("))
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    common = [control / MEMORY, control / BUFFER]
    observed = {}
    for depth in (1, 3, 16):
        observed[f"depth_{depth}"] = simulate(tool, environment, output / f"depth-{depth}", BENCH,
                                               [f"-GREAD_DEPTH={depth}"], [*common, reference, retimed],
                                               "P4_READ_TOKEN_PASS ")
    observed["upload_issue"] = simulate(tool, environment, output / "upload-issue", UPLOAD_BENCH,
                                         ["-GBUFFERED=1'b1"], [*common, control / FIFO, retimed, control / UPLOAD_CDC],
                                         "P4_UPLOAD_ISSUE_PASS ")
    result = {"scope": "P4 read-token cycle comparison and dual-clock upload regression, Verilator",
              "base_id": PARENT, "physical_hardware": False, "sources": source_evidence(sources),
              "candidate_sha256": digest(updated), "benches": {p.name: digest(p.read_bytes()) for p in (BENCH, UPLOAD_BENCH)},
              "observed": observed}
    proof = output / "result.json"
    proof.write_text(json.dumps(result, indent=2) + "\n")
    if RECEIPT.exists() and json.loads(RECEIPT.read_text()) != result:
        raise ValueError("P4 read-token comparison differs from the checked receipt")
    print(proof)


def verify_model(root, output):
    project = root / "model-project"
    preparation = (project / "preparation.json").read_bytes()
    base = json.loads(preparation)["expected_base_id"]
    manifest, sources = checked_deck(project, base)
    identity = manifest["base_id_preimage"]
    source_hash = digest(sources[ARBITER])
    directed = json.loads(RECEIPT.read_text())
    if (identity["parent"] != PARENT or identity["p4_read_token_sha256"] != source_hash or
            source_hash != directed["candidate_sha256"] or
            digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()) != base):
        raise ValueError("the Bank A read token source differs from the P4 candidate identity")
    replay = root / "board-top-replay"
    result = (replay / "result.json").read_bytes()
    summary = json.loads(result)
    if (summary["base_id"] != base or summary["candidate_preparation_sha256"] != digest(preparation) or
            summary["frames"] != 12 or summary["fps_first_to_last"] <= 30 or summary["misses_50ms"] != 0):
        raise ValueError("the native camera replay differs from the read-token candidate")
    suffix = "payload_dma__DOT__banks__BRA__0__KET____DOT__arbitration__DOT__read_expect_last"
    expectation = rf"CData/\*1:0\*/\s+\w*{suffix};"
    if not any(re.search(expectation, header.read_text()) for header in (replay / "obj").glob("V*.h")):
        raise ValueError("the board-top model did not elaborate both Bank A read token expectations")
    evidence = {"base_id": base, "source": ARBITER, "source_sha256": source_hash,
                "register": "payload_dma|banks[0].arbitration|read_expect_last[1:0]",
                "model_result_sha256": digest(result)}
    with output.open("x") as stream:
        stream.write(json.dumps(evidence, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("compare", "stage", "verify-model"))
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.action == "compare":
        compare(args.control.resolve(), args.output.resolve(), args.verilator)
    elif args.action == "stage":
        stage(args.control.resolve(), args.output.resolve())
    else:
        verify_model(args.control.resolve(), args.output.resolve())
