#!/usr/bin/env python3
"""Stage a registered Bank A PIO grant on the routed P4 control."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil

from stage import replace
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_read_token import simulate


BASE = "419269854ff16131ccca266f8cd9e8dfedff9dbb966fabc3f65a747c78057676"
PORT = "rtl/support/hawkeye_host_emif_port.sv"
MEMORY = "rtl/support/hawkeye_mem_pkg.sv"
TOP = f"{PROJECT}.sv"
QSF = f"{PROJECT}.qsf"
BENCH = HERE / "bank_a_pio_grant_tb.sv"
DIRECTED = HERE / "c8-bank-a-pio-grant-directed.json"
CONTROL = {
    PORT: "91a176c61e674ac2e4d7c4a6322a8581923c0aab4df0c03419685bb83e66d3c6",
    MEMORY: "069d34a532383111947bbdee96b06bb2313985ee28408334896e6497d4b3c31f",
    TOP: "adc075cb563b4931cec6f0fb33d4190a50d6b54606e5a70069517417fcf309be",
}


def port_candidate(original):
    source = replace(original.decode(), "module hawkeye_host_emif_port (", """module hawkeye_host_emif_port #(
    parameter bit REGISTER_PIO_GRANT = 1'b0
) (""")
    source = replace(source, "{IDLE, WRITE, WAIT_B, READ, WAIT_R, REPLY}",
                     "{IDLE, WRITE, WAIT_B, READ, WAIT_R, REPLY, LAUNCH}")
    source = replace(source, "    logic aw_sent, w_sent;", "    logic aw_sent, w_sent, offered_write;")
    source = replace(source, "    assign response_valid = state == REPLY;", """    // A true grant checks live DDR drain and current persona offers. LAUNCH
    // owns the port and dispatches from a registered tuple on the next edge.
    wire grant = state == IDLE && request_valid && request_ready;
    wire capture_offer = REGISTER_PIO_GRANT ? state == IDLE && request_valid : grant;
    wire launch_pio = REGISTER_PIO_GRANT ? state == LAUNCH : grant;
    wire launch_write = REGISTER_PIO_GRANT ? offered_write : request_write;
    wire launch_bad = (REGISTER_PIO_GRANT ? address[1:0] : request_address[1:0]) != 0;

    assign response_valid = state == REPLY;""")
    source = replace(source, "            value <= 0;", "            value <= 0;\n            offered_write <= 0;")
    source = replace(source, """            case (state)
                IDLE: if (request_valid && request_ready) begin
                    address <= request_address;
                    value <= request_data;
                    aw_sent <= 0;
                    w_sent <= 0;
                    response_data <= 0;
                    response_error <= request_address[1:0] != 0;
                    if (request_address[1:0] != 0)
                        state <= REPLY;
                    else
                        state <= request_write ? WRITE : READ;
                end""", """            if (capture_offer) begin
                address <= request_address;
                value <= request_data;
                offered_write <= request_write;
            end
            if (launch_pio) begin
                aw_sent <= 0;
                w_sent <= 0;
                response_data <= 0;
                response_error <= launch_bad;
                if (launch_bad)
                    state <= REPLY;
                else
                    state <= launch_write ? WRITE : READ;
            end else case (state)
                IDLE: if (REGISTER_PIO_GRANT && grant) state <= LAUNCH;""")
    return source.encode()


def sources_and_proof(sources):
    if any(digest(sources[name]) != expected for name, expected in CONTROL.items()):
        raise ValueError("expected the pinned P4 Bank A PIO inputs")
    changes = {
        PORT: port_candidate(sources[PORT]),
        TOP: replace(sources[TOP].decode(), "    hawkeye_host_emif_port a_host_arbiter (",
                     "    hawkeye_host_emif_port #(.REGISTER_PIO_GRANT(1'b1)) a_host_arbiter (").encode(),
    }
    proof = {"parent_base_id": BASE, "control_sha256": CONTROL,
             "candidate_sha256": {name: digest(data) for name, data in changes.items()},
             "testbench_sha256": digest(BENCH.read_bytes())}
    return changes, proof


def checked_sources(sources):
    changes, proof = sources_and_proof(sources)
    receipt = json.loads(DIRECTED.read_text())
    if any(receipt.get(key) != value for key, value in proof.items()):
        raise ValueError("Bank A PIO sources differ from the directed simulation")
    return changes


def compare(control, output, verilator):
    _, sources = checked_deck(control, BASE)
    changes, proof = sources_and_proof(sources)
    output.mkdir()
    candidate_port = output / Path(PORT).name
    candidate_port.write_bytes(changes[PORT])
    reference = output / "hawkeye_host_emif_port_control.sv"
    reference.write_text(replace(sources[PORT].decode(), "module hawkeye_host_emif_port (",
                                 "module hawkeye_host_emif_port_control ("))
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    observed = simulate(tool, environment, output / "directed", BENCH, [],
                        [control / MEMORY, reference, candidate_port], "P4_BANK_A_PIO_GRANT_PASS ")
    result = {"scope": "Bank A PIO grant, directed RTL simulation", **proof,
              "observed": observed, "physical_hardware": False, "routed_timing_measured": False}
    receipt = output / "result.json"
    receipt.write_text(json.dumps(result, indent=2) + "\n")
    if DIRECTED.exists() and json.loads(DIRECTED.read_text()) != result:
        raise ValueError("Bank A PIO simulation differs from the checked receipt")
    print(receipt)


def stage(control, output):
    decks = {name: checked_deck(control / name, BASE) for name in ("fit-project", "model-project")}
    fit_manifest, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if fit.keys() != model.keys() or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("P4 model and fit sources differ")
    changes = checked_sources(fit)
    identity = {**fit_manifest["base_id_preimage"], "parent": BASE,
                "p4_bank_a_pio_grant_sha256": {name: digest(data) for name, data in changes.items()},
                "p4_bank_a_pio_grant_receipt_sha256": digest(DIRECTED.read_bytes())}
    base = write_decks(output, decks, changes, identity)
    for name in decks:
        checked_deck(output / name, base)
    return base


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("compare", "stage"))
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.mode == "compare":
        compare(args.control.resolve(), args.output.resolve(), args.verilator)
    else:
        print(stage(args.control.resolve(), args.output.resolve()))
