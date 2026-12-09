#!/usr/bin/env python3
"""Compose the measured P4 grant cuts and single PCIe receive bank."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, replace, write_decks
from stage_c2h_reserve_boundary import DIRECTED as RESERVE_PROOF, TOP as C2H_TOP, checked_sources as reserve_sources
from stage_c8_bank_a_pio_grant import DIRECTED as BANK_PROOF, checked_sources as bank_sources
from stage_c8_shared_hip_rx import BASE, SHARED, TOP, sources as receive_sources
from test_c8_shared_hip_rx import BENCH, p4_bench


QSF = f"{PROJECT}.qsf"
ROUTED = HERE / "c8-pcie-followup-routed-fit.json"
RECEIVE_PROOF = HERE / "c8-shared-hip-rx-directed.json"
PERIPHERY = "PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION"
ASSIGNMENT = re.compile(rf"(?:set_location_assignment FF_X\d+_Y\d+_N\d+|set_instance_assignment -name {PERIPHERY} ON)"
                        rf" -to \{{([^}}]+)\}}(?: -entity {PROJECT})?")
DATA = re.compile(r"(?:payload_dma\|rx_sample_tlp|pcie\|application\|rx_sample)\[(\d{1,3})\]")
QUALIFIERS = {"payload_dma|rx_sample_error": SHARED + "error_q",
              "pcie|application|rx_error_q": SHARED + "error_q",
              "pcie|application|bar0_q": SHARED + "bar0_q"}


def receive_placement(qsf, measured):
    captures = {"pcie|application|rx_valid_q", SHARED + "data_q[99]"}
    for path in measured:
        target = path["target"].removesuffix("~DUPLICATE")
        data = DATA.fullmatch(target)
        if path["check"] != "setup" or float(path["slack_ns"]) >= 0:
            raise ValueError("expected a negative direct HIP setup path")
        if data and int(data[1]) < 256:
            captures.add(f"{SHARED}data_q[{int(data[1])}]")
        elif target in QUALIFIERS:
            captures.add(QUALIFIERS[target])
        else:
            raise ValueError(f"unrecognized direct HIP capture {target}")

    kept, retired = [], []
    for line in qsf.decode().splitlines():
        assignment = ASSIGNMENT.fullmatch(line)
        if assignment and (DATA.fullmatch(assignment[1]) or assignment[1] in QUALIFIERS):
            retired.append(assignment[1])
        else:
            kept.append(line)
    if not retired or any(SHARED in line for line in kept):
        raise ValueError("expected the original separate HIP captures")
    optimized = [*(f"{SHARED}data_q[{bit}]" for bit in range(256)),
                 *(SHARED + kind for kind in ("sop_q", "eop_q", "error_q", "bar0_q"))]
    kept.extend(("", "# Share the HIP data and qualifier capture beside the PCIe endpoint."))
    kept.extend(f"set_instance_assignment -name {PERIPHERY} ON -to {{{target}}} -entity {PROJECT}"
                for target in optimized)
    return ("\n".join(kept) + "\n").encode(), sorted(captures), retired


def shared_changes(original):
    changes = receive_sources(original)
    receipt = json.loads(RECEIVE_PROOF.read_bytes())
    if (receipt["parent_base_id"] != BASE or receipt["physical_hardware"] or receipt["routed_timing_measured"] or
            receipt["source_testbench_sha256"] != digest(BENCH.read_bytes()) or
            receipt["testbench_sha256"] != digest(p4_bench().encode()) or
            receipt["candidate_sha256"] != {name: digest(data) for name, data in changes.items()} or
            any(digest(original[name]) != pin for name, pin in receipt["control_sha256"].items()) or
            receipt["checks"]["cycles"] != 366 or receipt["checks"]["error_packets"] != 72):
        raise ValueError("the shared P4 receive sources differ from the directed comparison")
    return changes


def stage(control, output):
    decks = {kind: checked_deck(control / kind, BASE) for kind in ("fit-project", "model-project")}
    fit_preparation, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if fit.keys() != model.keys() or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("P4 control fit and model RTL differ")
    routed_bytes = ROUTED.read_bytes()
    routed = json.loads(routed_bytes)
    hip = routed["additional_paths"]["hip"]
    if (routed["base_id"] != BASE or not routed["fit_sources_verified"] or not routed["compile_pass"] or
            routed["fit_preparation_sha256"] != digest((control / "fit-project" / "preparation.json").read_bytes()) or
            not hip["four_corner_complete"] or not hip["related_clock_census_complete"] or
            len(hip["clock_pair_negative_rows"]) != hip["clock_pair_negative_total"]):
        raise ValueError("expected the exact P4 routed and related-clock timing results")
    fit[QSF], measured, retired = receive_placement(fit[QSF], hip["clock_pair_negative_rows"])

    bank = bank_sources(fit)
    receive = shared_changes(fit)
    original_port = "    hawkeye_host_emif_port a_host_arbiter ("
    registered_port = "    hawkeye_host_emif_port #(.REGISTER_PIO_GRANT(1'b1)) a_host_arbiter ("
    if (replace(fit[TOP].decode(), original_port, registered_port).encode() != bank[TOP] or
            set(bank) & set(receive) != {TOP} or C2H_TOP in bank or C2H_TOP in receive):
        raise ValueError("the directed P4 source changes overlap outside the expected top declaration")
    receive[TOP] = replace(receive[TOP].decode(), original_port, registered_port).encode()
    changes = {**bank, **receive, **reserve_sources(fit[C2H_TOP])}
    proof_hashes = {path.name: digest(path.read_bytes()) for path in (BANK_PROOF, RECEIVE_PROOF, RESERVE_PROOF)}
    identity = {**fit_preparation["base_id_preimage"], "parent": BASE,
                "quartus_qsf_sha256": digest(fit[QSF]), "p4_current_hip_targets": measured,
                "p4_shared_hip_retired_assignments": retired,
                "p4_local_grants_shared_rx_sha256": {name: digest(data) for name, data in changes.items()},
                "p4_local_grants_directed_receipts_sha256": proof_hashes,
                "p4_routed_parent_receipt_sha256": digest(routed_bytes)}
    base = write_decks(output, decks, changes, identity)
    for kind in decks:
        checked_deck(output / kind, base)
    result = {"scope": "P4 paired local-grant and shared HIP receive source staging", "base_id": base,
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "preparation_sha256": {kind: digest((output / kind / "preparation.json").read_bytes()) for kind in decks}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return base


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.control, args.output))
