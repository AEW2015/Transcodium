#!/usr/bin/env python3
"""Register the next packed PCM reader selection at the existing sample boundaries."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, replace, write_decks
from test_pcm_read_window import READER, exercise, prepare_testbench


BASE = "3fbc067a59c481de0526fb6c29cafb1ac5a75278991b06cc7f070cadfa64a25b"
QSF = f"{PROJECT}.qsf"
WIDTH = 8


def candidate(original):
    source = original.decode()
    source = replace(source, "    logic [4:0] offered, retired, emit_line, emit_lane;",
                     "    logic [4:0] offered, retired;")
    start = source.index("    assign emit_line = sample_index[8]")
    finish = source.index("\n    always_ff @(posedge clk) begin", start)
    source = source[:start] + """    typedef struct packed {
        logic [4:0] line;
        logic [3:0][4:0] byte_offset;
    } sample_selection_t;
    sample_selection_t selection;

    function automatic sample_selection_t select_sample(input logic [8:0] index, input logic pair_half);
        sample_selection_t decoded;
        decoded.line = index[8] ? {2'b10, index[5:3]} : {1'b0, index[7:4]};
        // A packed index is always a multiple of four. Lane bits occupy
        // zero bits of each source offset, so the selection needs no adder.
        for (int lane = 0; lane < 4; ++lane)
            decoded.byte_offset[lane] = index[8] ? {pair_half, index[2], 2'(lane), index[6]} :
                                                   {pair_half, index[3:2], 2'(lane)};
        return decoded;
    endfunction

    for (genvar lane = 0; lane < 4; lane++) begin : pixels
        assign sample_data[8*lane+:8] = lines[selection.line][{selection.byte_offset[lane],3'd0}+:8];
    end
""" + source[finish:]
    source = replace(source, "                    second_unit <= 0;\n                    sample_index <= 0;",
                     "                    second_unit <= 0;\n                    sample_index <= 0;\n"
                     "                    selection <= select_sample(9'd0, 1'b0);")
    source = replace(source, "                        sample_index <= sample_index + 9'd4;",
                     "                        sample_index <= sample_index + 9'd4;\n"
                     "                        selection <= select_sample(sample_index + 9'd4, second_unit);")
    source = replace(source, "                        second_unit <= !second_unit;",
                     "                        second_unit <= !second_unit;\n"
                     "                        selection <= select_sample(9'd0, !second_unit);")
    return source.encode()


def compare(control, output, verilator):
    _, sources = checked_deck(control, BASE)
    output.mkdir()
    bench = output / "reader_tb.cpp"
    bench_hash = prepare_testbench(bench)
    original = sources[READER]
    updated = candidate(original)
    changed = output / Path(READER).name
    changed.write_bytes(updated)
    helper = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](verilator)
    environment = helper["verilator_environment"](tool)
    baseline = exercise(tool, environment, WIDTH, control / READER, bench, output / "control")
    proposed = exercise(tool, environment, WIDTH, changed, bench, output / "candidate")
    if baseline != proposed:
        raise ValueError("the registered PCM selection changed read window or picture cadence")
    proof = {"scope": "isolated exact P4 PCM reader registered selection and byte comparison", "physical_hardware": False,
             "base_id": BASE, "reader_sha256": digest(original), "candidate_reader_sha256": digest(updated),
             "generated_testbench_sha256": bench_hash, "read_window": WIDTH, "cases": proposed}
    (output / "result.json").write_text(json.dumps(proof, indent=2) + "\n")
    print(output / "result.json")


def checked_reader(fit, receipt):
    updated = candidate(fit[READER])
    proof = json.loads(receipt.read_text())
    if (proof["base_id"] != BASE or proof["reader_sha256"] != digest(fit[READER]) or
            proof["candidate_reader_sha256"] != digest(updated) or proof["read_window"] != WIDTH or
            [row["minimum_memory_response_cycles"] for row in proof["cases"]] != [8, 24] or
            any(row["samples"] != 3_133_440 or row["reads"] != 97_920 for row in proof["cases"])):
        raise ValueError("the packed PCM comparison does not bind the next-index selector")
    return {READER: updated}, {"p4_packed_registered_address_sha256": digest(updated),
                              "p4_pcm_sample_select_receipt_sha256": digest(receipt.read_bytes())}


def stage(control, receipt, output):
    decks = {name: checked_deck(control / name, BASE) for name in ("model-project", "fit-project")}
    prep, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if set(model) != set(fit) or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("the exact P4 model and fit RTL differ")
    changes, fields = checked_reader(fit, receipt)
    identity = {**prep["base_id_preimage"], "parent": BASE, **fields}
    print(write_decks(output, decks, changes, identity))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    test, build = actions.add_parser("compare"), actions.add_parser("stage")
    for command in (test, build):
        command.add_argument("control", type=lambda value: Path(value).resolve())
        command.add_argument("output", type=lambda value: Path(value).resolve())
    test.add_argument("--verilator", default="verilator")
    build.add_argument("receipt", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    if args.action == "compare":
        compare(args.control, args.output, args.verilator)
    else:
        stage(args.control, args.receipt, args.output)
