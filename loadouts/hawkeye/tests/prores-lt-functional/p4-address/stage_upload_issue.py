#!/usr/bin/env python3
"""Stage and test a local DDR-side issue buffer for the P4 upload FIFO."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_writer_ingress import BUFFER, BUFFER_SHA


PARENT = "6994b4ae8414fadcac65cc9b463112ec001d8a3c880e38deb0fee3a63ef08eb4"
SOURCE = "prepared/native_dma/hawkeye_dma_write_cdc.sv"
SOURCE_SHA = "5f7730af815f29635e4fb77509fa5b207f6e754348e5ce11d69013bc73a52ad5"
ARBITER = "prepared/native_dma/hawkeye_dma_bank_arbiter.sv"
FIFO = "codec-rtl/native_stream_async_fifo.sv"
MEMORY = "rtl/support/hawkeye_mem_pkg.sv"
BENCH = HERE / "upload_issue_tb.sv"
RECEIPT = HERE / "upload-issue-comparison.json"
INSTANCE = "payload_dma|bulk_upload|crossing[0].port_cdc|write_issue"


def candidate(original):
    if digest(original) != SOURCE_SHA:
        raise ValueError("expected the exact P4 upload clock crossing")
    source = replace(original.decode(), "    logic [358:0] write_word;",
                     "    logic fifo_write_valid, fifo_write_ready;\n    logic [358:0] write_word, fifo_write_word;")
    source = replace(source, """        .r_valid(write_valid), .r_ready(write_pop), .r_data(write_word), .r_available()
    );""", """        .r_valid(fifo_write_valid), .r_ready(fifo_write_ready), .r_data(fifo_write_word), .r_available()
    );

    // Only local registered free space advances the async FIFO pointer.
    // The complete AXI command stays local until both AW and W retire.
    hawkeye_pr_read_buffer #(.WIDTH(359), .PARITY_STORAGE(1'b1)) write_issue (
        .clk(memory_clk), .reset_n(memory_reset[1]),
        .input_valid(fifo_write_valid), .input_ready(fifo_write_ready), .input_payload(fifo_write_word),
        .output_valid(write_valid), .output_ready(write_pop), .output_payload(write_word), .empty()
    );""")
    return source.encode()


def source_evidence(sources):
    if digest(sources[BUFFER]) != BUFFER_SHA:
        raise ValueError("the existing elastic buffer differs from the checked RTL")
    return {name: digest(sources[name]) for name in (ARBITER, BUFFER, FIFO, MEMORY, SOURCE)}


def stage(control, output):
    decks = {name: checked_deck(control / name, PARENT) for name in ("fit-project", "model-project")}
    fit, fit_sources = decks["fit-project"]
    _, model_sources = decks["model-project"]
    if any(data != model_sources[name] for name, data in fit_sources.items() if name != f"{PROJECT}.qsf"):
        raise ValueError("P4 fit and model sources differ")
    updated = candidate(fit_sources[SOURCE])
    receipt = json.loads(RECEIPT.read_text())
    if (receipt["candidate_sha256"] != digest(updated) or receipt["sources"] != source_evidence(fit_sources) or
            receipt["testbench_sha256"] != digest(BENCH.read_bytes())):
        raise ValueError("staged sources differ from the directed regression")
    identity = {**fit["base_id_preimage"], "parent": PARENT, "p4_upload_issue_sha256": digest(updated)}
    print(write_decks(output, decks, {SOURCE: updated}, identity))


def compare(control, output, verilator):
    _, sources = checked_deck(control, PARENT)
    evidence = source_evidence(sources)
    updated = candidate(sources[SOURCE])
    output.mkdir(parents=True)
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    transcripts = {}
    for buffered, (name, source) in enumerate((("control", sources[SOURCE]), ("candidate", updated))):
        work = output / name
        work.mkdir()
        rtl = work / Path(SOURCE).name
        rtl.write_bytes(source)
        obj = work / "obj"
        with (work / "build.log").open("w") as log:
            subprocess.run([tool, "--binary", "--timing", "--assert", "-Wno-TIMESCALEMOD", "-j", "1",
                            f"-GBUFFERED=1'b{buffered}", "--top-module", "upload_issue_tb", "--Mdir", obj,
                            control / MEMORY, control / BUFFER, control / FIFO, control / ARBITER, rtl, BENCH],
                           env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
        run = subprocess.run([obj / "Vupload_issue_tb"], cwd=work, text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=30)
        (work / "run.log").write_text(run.stdout)
        run.check_returncode()
        end = [line for line in run.stdout.splitlines() if line.startswith("P4_UPLOAD_ISSUE_PASS ")]
        if len(end) != 1:
            raise ValueError(f"{name} did not complete the upload regression")
        transcripts[name] = end[0]
    result = {"scope": "P4 dual-clock H2C write issue and Bank A arbiter, Verilator directed comparison",
              "base_id": PARENT, "physical_hardware": False, "sources": evidence,
              "candidate_sha256": digest(updated), "testbench_sha256": digest(BENCH.read_bytes()),
              "observed": transcripts}
    proof = output / "result.json"
    proof.write_text(json.dumps(result, indent=2) + "\n")
    if RECEIPT.exists() and json.loads(RECEIPT.read_text()) != result:
        raise ValueError("upload issue regression differs from the checked receipt")
    print(proof)


def verify_model(root, output):
    project = root / "model-project"
    preparation = (project / "preparation.json").read_bytes()
    base = json.loads(preparation)["expected_base_id"]
    manifest, sources = checked_deck(project, base)
    identity = manifest["base_id_preimage"]
    source_hash = digest(sources[SOURCE])
    directed = json.loads(RECEIPT.read_text())
    if (identity["parent"] != PARENT or identity["p4_upload_issue_sha256"] != source_hash or
            source_hash != directed["candidate_sha256"] or digest(sources[BUFFER]) != BUFFER_SHA or
            digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()) != base):
        raise ValueError("the Bank A upload issue source differs from the P4 candidate identity")
    replay = root / "board-top-replay"
    result = (replay / "result.json").read_bytes()
    summary = json.loads(result)
    if (summary["base_id"] != base or summary["candidate_preparation_sha256"] != digest(preparation) or
            summary["frames"] != 12 or summary["fps_first_to_last"] <= 30 or summary["misses_50ms"] != 0):
        raise ValueError("the native camera replay differs from the upload issue candidate")
    hierarchy = "payload_dma__DOT__bulk_upload__DOT__crossing__BRA__0__KET____DOT__port_cdc__DOT__write_issue"
    pattern = rf"\b\w*{hierarchy}__DOT__(\w+);"
    registers = {name for header in (replay / "obj").glob("V*.h") for name in re.findall(pattern, header.read_text())}
    required = {"occupied", "read_bank", "write_bank", "head", "spare"}
    if not required.issubset(registers):
        raise ValueError("the board-top model did not elaborate the Bank A upload issue buffer")
    evidence = {"base_id": base, "source": SOURCE, "source_sha256": source_hash, "instance": INSTANCE,
                "registers": sorted(required), "model_result_sha256": digest(result)}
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
