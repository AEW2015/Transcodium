#!/usr/bin/env python3
"""Register the P4 Bank A verification operands before comparing byte groups."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks


PARENT = "97bf3b594416d17f3c5f396fb6d06c639f8ae117b8b54bd4b46d685f55f2747e"
PREPARATIONS = {
    "fit-project": "a86bb37dc4f75ca4e65f37eb123259cc5e6716de0d9cd8c048379f41e569ceb8",
    "model-project": "96a53572d21afd263a979ed6b2680ff011b57d8debe70a31a701d5190a4f341e",
}
SOURCE = "prepared/emif/hawkeye_emif_batch.sv"
SOURCE_SHA = "9bf9d0add882723c22e187ffe2d1078a343327ed4463146f0113f65661de411c"
DONOR = HERE.parents[2] / "quartus/common-pr/sources/v13" / SOURCE
RECEIPT = HERE / "verify-compare-comparison.json"


def candidate(original):
    if digest(original) != SOURCE_SHA:
        raise ValueError("expected the exact P4 EMIF adapter")
    donor = DONOR.read_text()
    start = donor.index("    if (MEM_WIDTH == 512) begin : bank_b_verify")
    end = donor.index("    if (INTERLEAVE_READS) begin : interleaved", start)
    capture = donor[start:end].replace("MEM_WIDTH == 512) begin : bank_b_verify",
                                       "MEM_WIDTH == 256) begin : bank_a_verify", 1)
    capture = replace(capture,
                      "        // Keep the returned tag, selected DDR half and its expected write\n"
                      "        // together. The sibling native response can arrive on the next clock.",
                      "        // Capture the ordered tag and both operands before comparing bytes.\n"
                      "        // Each native response can replace this stage on the next clock.")
    source = replace(original.decode(), "    wire [255:0] aligned_read;", """    wire [255:0] aligned_read;
    wire capture_verify = state == READBACK && verify_return && verify_head < verify_tail;
    wire compare_verify, captured_verify;
    wire [INDEX_BITS-1:0] compare_index;
    wire [255:0] compare_data, compare_expected;
    wire [31:0] compare_keep;""")
    source = replace(source, "    if (INTERLEAVE_READS) begin : interleaved",
                     capture + "    if (INTERLEAVE_READS) begin : interleaved")
    source = replace(source, "!command_valid && !return_valid && !verification_pending;",
                     "!command_valid && !return_valid && !captured_verify && !verification_pending;")
    source = replace(source,
                     "            verification_pending <= state == READBACK && verify_return && verify_head < verify_tail;",
                     """            verification_pending <= compare_verify;
            if (compare_verify) begin
                verified_index <= compare_index;
                for (int group = 0; group < 4; group++) begin
                    mismatch_groups[group] <= group_mismatch(compare_expected[group*64 +: 64],
                        compare_data[group*64 +: 64], compare_keep[group*8 +: 8]);
                end
            end""")
    source = replace(source, "send == count && verify_head == verify_tail && !verification_pending",
                     "send == count && verify_head == verify_tail && !captured_verify && !verification_pending")
    source = replace(source, """                        if (verify_return && verify_head < verify_tail) begin
                            verified_index <= head_index;
                            for (int group = 0; group < 4; group++) begin
                                mismatch_groups[group] <= group_mismatch(data_pool[head_index][group*64 +: 64],
                                    aligned_read[group*64 +: 64], keep_pool[head_index][group*8 +: 8]);
                            end
                            verify_head <= verify_head + 1'b1;
                        end""", """                        if (capture_verify)
                            verify_head <= verify_head + 1'b1;""")
    return source.encode()


def source_proof(sources, helpers):
    testbench = helpers["TESTBENCH"].read_text()
    directed = helpers["make_directed"](testbench).encode()
    proof = {"control_batch_sha256": digest(sources[SOURCE]),
             "candidate_batch_sha256": digest(candidate(sources[SOURCE])),
             "donor_batch_sha256": digest(DONOR.read_bytes()),
             "support_sha256": {name: digest(sources[name]) for name in helpers["SUPPORT"]},
             "directed_testbench_sha256": digest(directed)}
    return directed, proof


def compare(control, output, verilator, helpers):
    _, sources = checked_deck(control, PARENT)
    directed, proof = source_proof(sources, helpers)
    output.mkdir()
    updated = output / Path(SOURCE).name
    updated.write_bytes(candidate(sources[SOURCE]))
    bench = output / helpers["TESTBENCH"].name
    bench.write_bytes(directed)
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    support = [control / name for name in helpers["SUPPORT"]]
    runs = []
    for label, source in (("control", control / SOURCE), ("candidate", updated)):
        runs.append(helpers["run_model"](tool, environment, output / label, bench, source, support, build_jobs=1))
    (control_delay, control_trace), (candidate_delay, candidate_trace) = runs
    profiles = []
    for profile in sorted(control_delay):
        width, interleaved = profile
        original, trial = control_trace[profile], candidate_trace[profile]
        delay = candidate_delay[profile] - control_delay[profile]
        if delay != (width == 256) or (width == 512 and original != trial):
            raise ValueError(f"unexpected verification latency or untouched path changes for {profile}")
        reads = helpers["response_sequence"](trial, 4, 3)
        writes = helpers["response_sequence"](trial, 5, 2)
        if reads != helpers["response_sequence"](original, 4, 3) or writes != helpers["response_sequence"](original, 5, 2):
            raise ValueError(f"AXI response data or order changed for {profile}")
        profiles.append({"native_width": width, "interleaved_reads": bool(interleaved), "exact_reads": len(reads),
                         "exact_writes": len(writes), "consecutive_verification_reads": 8, "alternating_faults": 4,
                         "control_last_native_r_to_first_b_cycles": control_delay[profile],
                         "candidate_last_native_r_to_first_b_cycles": candidate_delay[profile]})
    result = {"scope": "P4 EMIF batch RTL and native memory model", "base_id": PARENT, "hardware_run": False,
              **proof, "profiles": profiles}
    report = output / RECEIPT.name
    report.write_text(json.dumps(result, indent=2) + "\n")
    if RECEIPT.exists() and json.loads(RECEIPT.read_text()) != result:
        raise ValueError("the P4 verification comparison differs from the checked receipt")
    print(report)


def stage(control, output, helpers, *, complete=False):
    decks = {}
    for project, expected in PREPARATIONS.items():
        root = control / project
        if digest((root / "preparation.json").read_bytes()) != expected:
            raise ValueError(f"expected the exact P4 worker-request {project}")
        decks[project] = checked_deck(root, PARENT)
    fit, fit_sources = decks["fit-project"]
    _, model_sources = decks["model-project"]
    qsf = f"{PROJECT}.qsf"
    if any(data != model_sources[name] for name, data in fit_sources.items() if name != qsf):
        raise ValueError("P4 fit and board model RTL differ")
    _, source_hashes = source_proof(fit_sources, helpers)
    receipt = json.loads(RECEIPT.read_text())
    if receipt["base_id"] != PARENT or any(receipt[key] != value for key, value in source_hashes.items()):
        raise ValueError("staged P4 verification sources differ from the directed comparison")
    updated = candidate(fit_sources[SOURCE])
    changes = {SOURCE: updated}
    identity = {**fit["base_id_preimage"], "parent": PARENT, "quartus_qsf_sha256": digest(fit_sources[qsf]),
                "p4_bank_a_verify_compare_sha256": digest(updated)}
    if complete:
        import test_base_return_capture as base
        import test_completion_capture as completion
        import test_level_compare as level

        response, response_proof = base.sources_and_proof(fit_sources)
        mailbox, mailbox_proof = completion.source_proof(fit_sources)
        coefficients, _, coefficient_proof = level.candidate(fit_sources[level.SOURCE])
        for evidence, proof in ((base.RECEIPT, response_proof), (completion.RECEIPT, mailbox_proof),
                                (level.RECEIPT, coefficient_proof)):
            receipt = json.loads(evidence.read_text())
            if receipt["base_id"] != PARENT or any(receipt[key] != value for key, value in proof.items()):
                raise ValueError(f"staged P4 sources differ from {evidence.name}")
        changes.update(response)
        changes[completion.SOURCE] = mailbox
        changes[level.SOURCE] = coefficients
        identity["p4_timing_capture_sha256"] = {name: digest(data) for name, data in changes.items()}
    print(write_decks(output, decks, changes, identity))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("compare", "stage"))
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--complete", action="store_true", help="include verified read return, PCIe, and LEVEL changes")
    args = parser.parse_args()
    helpers = run_path(str(HERE.parent / "p1-readback/run.py"))
    if args.action == "compare":
        if args.complete:
            parser.error("--complete applies only to staging")
        compare(args.control.resolve(), args.output.resolve(), args.verilator, helpers)
    else:
        stage(args.control.resolve(), args.output.resolve(), helpers, complete=args.complete)
