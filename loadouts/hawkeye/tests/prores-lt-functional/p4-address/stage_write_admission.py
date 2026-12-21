#!/usr/bin/env python3
"""Use the fitted P1 duplicate stages and measured HIP sites in the P4 deck."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import sys

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks


PARENT = "4b874c0e1efc20993746343efa6ce6ef63a7241b4dd4e49ce5279e9333de6c43"
BRIDGE = "prepared/emif/hawkeye_emif_batch.sv"
C2H = "prepared/native_dma/hawkeye_dma_c2h.sv"
DONOR_SHA = "94eeebdcc6fbaaccac4e388f0f21fa5a70e142eaf186ea193625118aa8cf7ee4"
QSF = f"{PROJECT}.qsf"
PLACEMENTS = {
    "pcie|application|rx_error_q": "FF_X21_Y36_N20",
    "payload_dma|native_tx|ready_delayed": "FF_X18_Y40_N11",
    "pcie|application|rx_sample[97]": "FF_X21_Y31_N20",
    "pcie|application|rx_sample[75]": None,
}


def duplicate_pipeline(original, fitted_p1):
    if digest(original) != "7b76e6f62fceaf9acd87af6a5039f15aaaa91adf2d337ce43ba9ea7e35271334":
        raise ValueError("expected the exact P4 captured-operand batch adapter")
    if digest(fitted_p1) != DONOR_SHA:
        raise ValueError("expected the timing-qualified P1 duplicate pipeline")
    candidate, donor = original.decode(), fitted_p1.decode()
    candidate = replace(candidate, "    logic address_saved, data_saved;",
                        "    logic address_saved, address_match_valid, duplicate_match_valid, data_saved;")
    candidate = replace(candidate, "    logic [63:0] saved_address;",
                        "    logic [63:0] saved_address;\n    logic [3:0] saved_address_match[DEPTH];")
    candidate = replace(candidate, "    logic duplicate_address;", "    logic duplicate_match, duplicate_address;")
    original_flush = "    wire flush = count != 0 && (count == POOL_BITS'(DEPTH) || (&collect_wait) || duplicate_address);"
    candidate = replace(candidate, original_flush, re.search(r"    wire flush = .*?;", donor, re.S).group())
    anchor = "    assign awready = calibrated"
    old_comb = candidate[candidate.index("    always_comb begin\n        duplicate_address = 0;"):candidate.index(anchor)]
    new_comb = donor[donor.index("    always_comb begin\n        duplicate_match = 0;"):donor.index(anchor)]
    candidate = replace(candidate, old_comb, new_comb)
    start = "    // Stage every comparison after capturing AW."
    end = "    // The command slot preserves acceptance order"
    candidate = replace(candidate, end, donor[donor.index(start):donor.index(end)] + end)
    candidate = replace(candidate, "            address_saved <= 0;\n            data_saved <= 0;",
                        "            address_saved <= 0;\n            address_match_valid <= 0;\n"
                        "            duplicate_match_valid <= 0;\n            data_saved <= 0;")
    anchor = "            if (awvalid && awready) begin"
    candidate = replace(candidate, anchor, "            address_match_valid <= address_saved;\n"
                        "            duplicate_match_valid <= address_saved && address_match_valid;\n" + anchor)
    return replace(candidate, "else if (!flush && address_saved && data_saved)",
                   "else if (!flush && address_saved && duplicate_match_valid && data_saved)").encode()


def gather_slots(original):
    if digest(original) != "92d01653487e7a11c8bff23bc5a4a513a94665e0ee030c466a16b16964dffc7b":
        raise ValueError("expected the exact C2H capture source")
    candidate = replace(original.decode(), "    logic [2:0] fill_index, send_index;",
                        "    logic [2:0] fill_index, send_index;\n    logic [7:0] fill_slot;")
    for indent in (12, 24):
        prefix = "\n" + " " * indent
        before = prefix + "fill_index <= 0;"
        candidate = replace(candidate, before + "\n", before + prefix + "fill_slot <= 8'b00000001;\n")
    return replace(candidate, """                            for (int lane = 0; lane < 32; lane++)
                                payload_buffer[fill_index][lane*8 +: 8] <=
                                    32'(lane) < bytes_remaining_in_burst ? response_data[lane*8 +: 8] : 8'd0;
                            if (expected_read_last)
                                state <= SEND_FIRST;
                            else
                                fill_index <= fill_index + 1'b1;""", """                            // The saved one-hot slot drives each payload row directly.
                            for (int slot = 0; slot < 8; slot++)
                                if (fill_slot[slot])
                                    for (int lane = 0; lane < 32; lane++)
                                        payload_buffer[slot][lane*8 +: 8] <=
                                            32'(lane) < bytes_remaining_in_burst ? response_data[lane*8 +: 8] : 8'd0;
                            if (expected_read_last)
                                state <= SEND_FIRST;
                            else begin
                                fill_index <= fill_index + 1'b1;
                                fill_slot <= fill_slot << 1;
                            end""").encode()


def constrain_hip(qsf):
    source = qsf.decode()
    for endpoint, site in PLACEMENTS.items():
        target = f"-to {{{endpoint}}}"
        if target in source or (site and re.search(rf"\b{site}\b", source)):
            raise ValueError(f"overlapping PCIe capture or site at {endpoint}")
        source += ("set_instance_assignment -name PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION ON "
                   f"{target} -entity {PROJECT}\n")
        if site:
            source += f"set_location_assignment {site} {target}\n"
    return source.encode()


def compare(project, fitted_p1, output, verilator):
    p1 = HERE.parent / "p1-readback"
    old_path = sys.path[:]
    sys.path.insert(0, str(p1))
    try:
        helpers = run_path(str(p1 / "run.py"))
        bench_helpers = run_path(str(p1 / "stage.py"))
    finally:
        sys.path[:] = old_path
    _, sources = checked_deck(project, PARENT)
    output.mkdir()
    candidate = output / Path(BRIDGE).name
    candidate.write_bytes(duplicate_pipeline(sources[BRIDGE], fitted_p1.read_bytes()))
    bench = output / helpers["TESTBENCH"].name
    bench.write_text(bench_helpers["make_aw_directed"](helpers["TESTBENCH"].read_text()))
    support = [project / name for name in helpers["SUPPORT"]]
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    results = [helpers["run_model"](tool, environment, output / label, bench, rtl, support, build_jobs=1)
               for label, rtl in (("control", project / BRIDGE), ("candidate", candidate))]
    (before, before_trace), (after, after_trace) = results
    profiles = []
    for mode in sorted(before):
        if before[mode] != after[mode]:
            raise ValueError(f"readback completion changed for width and mode {mode}")
        totals = []
        for kind, fields in ((4, 3), (5, 2)):
            old = helpers["response_sequence"](before_trace[mode], kind, fields)
            new = helpers["response_sequence"](after_trace[mode], kind, fields)
            if old != new:
                raise ValueError(f"response bytes or order changed for width and mode {mode}")
            totals.append(len(new))
        profiles.append({"memory_width": mode[0], "interleaved": bool(mode[1]), "exact_reads": totals[0],
                         "exact_writes": totals[1], "last_native_r_to_first_b_cycles": after[mode]})
    for label in ("control", "candidate"):
        trace = (output / label / "run.log").read_text()
        if trace.count("AW_MATCH_PARKED_DESCRIPTOR_PASS") != len(profiles):
            raise ValueError(f"missing parked duplicate address and late data check in {label}")
    proof = {"scope": "P4 independent AW and W handshakes and parked duplicate write retirement",
             "hardware_run": False, "predecessor_base_id": PARENT, "control_sha256": digest(sources[BRIDGE]),
             "candidate_sha256": digest(candidate.read_bytes()), "p1_donor_sha256": DONOR_SHA,
             "directed_testbench_sha256": digest(bench.read_bytes()), "profiles": profiles}
    (output / "result.json").write_text(json.dumps(proof, indent=2) + "\n")


def stage(control, fitted_p1, output, bridge_proof):
    decks = {kind: checked_deck(control / kind, PARENT) for kind in ("model-project", "fit-project")}
    fit_preparation, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if any(data != model[name] for name, data in fit.items() if name != QSF):
        raise ValueError("P4 fit and model decks differ")
    changes = {BRIDGE: duplicate_pipeline(fit[BRIDGE], fitted_p1.read_bytes()), C2H: gather_slots(fit[C2H])}
    proof = json.loads(bridge_proof.read_text())
    if proof["predecessor_base_id"] != PARENT or proof["candidate_sha256"] != digest(changes[BRIDGE]):
        raise ValueError("the prepared Bank A source differs from the directed replay")
    fit[QSF] = constrain_hip(fit[QSF])
    identity = {**fit_preparation["base_id_preimage"], "parent": PARENT,
                "registered_duplicate_sha256": digest(changes[BRIDGE]),
                "c2h_onehot_gather_sha256": digest(changes[C2H]), "fitted_p1_donor_sha256": DONOR_SHA,
                "quartus_qsf_sha256": digest(fit[QSF]), "pcie_capture_sites": PLACEMENTS}
    print(write_decks(output, decks, changes, identity))


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for label in ("compare", "stage"):
        command = commands.add_parser(label)
        for name in ("control", "fitted_p1", "output"):
            command.add_argument(name, type=lambda value: Path(value).resolve())
        if label == "compare":
            command.add_argument("--verilator", default="verilator")
        else:
            command.add_argument("bridge_proof", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    if args.action == "compare":
        compare(args.control, args.fitted_p1, args.output, args.verilator)
    else:
        stage(args.control, args.fitted_p1, args.output, args.bridge_proof)


if __name__ == "__main__":
    main()
