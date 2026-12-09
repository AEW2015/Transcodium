#!/usr/bin/env python3
"""Build a source-only opt-in shared HIP receive register for exact da58770."""

from argparse import ArgumentParser
from csv import DictReader
import json
from pathlib import Path
import re

from replay_wide_av1_transport import replace
from stage_p1_wide_av1 import PROJECT, QSF, canonical, paired_sources, sha
from stage_q116_physical_transport import DUPLICATE, FABRIC_CAPTURE, HIP_CLOCK, PLACEMENT


BASE = "da58770ea3e278ddd294f7efd7635063b2a9bd7ec0ce7424427d3d611b880500"
PCIE = "hawkeye_pcie_native_mailbox.sv"
APP = "hawkeye_native_dma_mailbox.sv"
PAYLOAD = "prepared/native_dma/hawkeye_payload_transport.sv"
CONNECT = "hawkeye_payload_fit.svh"
TOP = "hawkeye_prores_av1_fit.sv"
SHARED_DATA = "pcie|shared_rx_capture.data_q"
RX_ERROR = "pcie|application|rx_error_q"
HIP_AUDIT_SHA = "7cac4b902d91f2824d1e9d68b82d624d4c2068c237b3986b812280476a69e992"
HIP_FAILURES_SHA = "2013784629569142bf7f83ae3567eab95ae8e0a4a4a06657607811cc1497e8d1"
CONTROL_QSF_SHA = "6c965e4282970b4a2dacdd1a785073fe60a83301e1cfc0a1efccff6b9d0ae715"
LOCATION = re.compile(r"set_location_assignment (FF_X\d+_Y\d+_N\d+) -to \{([^}]+)\}")
RECEIVE_ASSIGNMENT = re.compile(r"(?:set_location_assignment FF_X\d+_Y\d+_N\d+|"
                                rf"set_instance_assignment -name {PLACEMENT} (?:ON|OFF)) -to "
                                r"\{([^}]+)\}(?: -entity [^\s]+)?")
COVERAGE = {(f"{speed} 900mV {temp}C Model", check) for speed in ("Slow", "Fast")
            for temp in (0, 100) for check in ("setup", "hold")}


def controls(paired):
    base, prep, _ = paired_sources(paired)
    model = paired / "model-project"
    if base != BASE or sha(canonical(prep["model-project"]["base_id_preimage"])) != BASE:
        raise ValueError("expected the exact routed da58770 q116 source pair")
    return model, prep["model-project"]["direct_files"]


def sources(model):
    before = {name: (model / name).read_text() for name in (PCIE, APP, PAYLOAD, CONNECT, TOP)}
    pcie = replace(before[PCIE], "module hawkeye_pcie_native_mailbox (", """module hawkeye_pcie_native_mailbox #(
    parameter bit SHARED_RX_CAPTURE = 1'b0
) (""")
    export = "    assign {core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error, core_rx_tlp} =\n"
    pcie = replace(pcie, export + "           {rx_valid, rx_sop, rx_eop, rx_error, rx_data};", """    wire [255:0] received_data;
    if (SHARED_RX_CAPTURE) begin : shared_rx_capture
        // Both consumers already latch their controls on this edge.
        // Keep a single physical first-stage data bank at the HIP boundary.
        (* preserve, dont_replicate *) logic [255:0] data_q;
        always_ff @(posedge core_clk) data_q <= rx_data;
        assign received_data = data_q;
    end else begin : raw_rx
        assign received_data = rx_data;
    end
    assign {core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error, core_rx_tlp} =
           {rx_valid, rx_sop, rx_eop, rx_error, received_data};""")
    pcie = replace(pcie, "    hawkeye_native_dma_mailbox application (",
                   "    hawkeye_native_dma_mailbox #(.RX_DATA_CAPTURED(SHARED_RX_CAPTURE)) application (")
    pcie = replace(pcie, ".rx_bar(rx_bar), .rx_data(rx_data),", ".rx_bar(rx_bar), .rx_data(received_data),")

    application = replace(before[APP], "module hawkeye_native_dma_mailbox (", """module hawkeye_native_dma_mailbox #(
    parameter bit RX_DATA_CAPTURED = 1'b0
) (""")
    application = replace(application, """    // Pipeline the Hard IP pins before decoding TLPs in fabric.
    always_ff @(posedge clk) begin
        rx_sample <= rx_data[159:0];""", """    if (RX_DATA_CAPTURED) begin : shared_rx_data
        assign rx_sample = rx_data[159:0];
    end else begin : private_rx_data
        always_ff @(posedge clk) rx_sample <= rx_data[159:0];
    end

    // Sample the receive qualifiers at the data bank's capture edge.
    always_ff @(posedge clk) begin""")

    payload = replace(before[PAYLOAD], "    parameter int MEMORY_BANKS = 2\n",
                      "    parameter int MEMORY_BANKS = 2,\n    parameter bit RX_DATA_CAPTURED = 1'b0\n")
    payload = replace(payload, """    // Register the native Hard IP RX pins before decoding the CplD fields.
    always_ff @(posedge core_clk) begin
        rx_sample_valid <= reset_n && rx_valid;
        {rx_sample_sop, rx_sample_eop, rx_sample_error, rx_sample_tlp} <= {rx_sop, rx_eop, rx_error, rx_tlp};
    end""", """    if (RX_DATA_CAPTURED) begin : shared_rx_data
        assign rx_sample_tlp = rx_tlp;
    end else begin : private_rx_data
        always_ff @(posedge core_clk) rx_sample_tlp <= rx_tlp;
    end

    always_ff @(posedge core_clk) begin
        rx_sample_valid <= reset_n && rx_valid;
        {rx_sample_sop, rx_sample_eop, rx_sample_error} <= {rx_sop, rx_eop, rx_error};
    end""")
    connect = replace(before[CONNECT], "    hawkeye_payload_transport #(.MEMORY_BANKS(ACTIVE_STREAMS[1] ? 2 : 1)) payload_dma (",
                      "    hawkeye_payload_transport #(.MEMORY_BANKS(ACTIVE_STREAMS[1] ? 2 : 1), .RX_DATA_CAPTURED(1'b1)) payload_dma (")
    top = replace(before[TOP], "    hawkeye_pcie_native_mailbox pcie (",
                  "    hawkeye_pcie_native_mailbox #(.SHARED_RX_CAPTURE(1'b1)) pcie (")
    return {name: data.encode() for name, data in zip((PCIE, APP, PAYLOAD, CONNECT, TOP),
                                                     (pcie, application, payload, connect, top), strict=True)}


def stable_qsf(data):
    return re.sub(rb"(?m)^set_global_assignment -name LAST_QUARTUS_VERSION .*\n", b"", data)


def assignment(name):
    return f"set_instance_assignment -name {PLACEMENT} ON -to {{{name}}} -entity {PROJECT}"


def hip_assignments(lines):
    return {line: setting[1] for line in lines if (setting := RECEIVE_ASSIGNMENT.fullmatch(line)) and
            setting[1].startswith(("pcie|", "payload_dma|"))}


def hip_overlay(paired, signoff, *, fit_qsf=None):
    """Build an exact fit-only QSF from the routed narrow control and optional PHY overlay."""
    controls(paired)
    raw_audit = (signoff / "bound-audit.json").read_bytes()
    failure_path = signoff / "hip/failing.tsv"
    original = stable_qsf((paired / "fit-project" / QSF).read_bytes())
    summary = (signoff / "routed-timing.json").read_bytes()
    named = json.loads(raw_audit)
    with failure_path.open() as stream:
        rows = list(DictReader(stream, delimiter="\t"))
    if (sha(raw_audit) != HIP_AUDIT_SHA or named["base_id"] != BASE or
            named["routed_summary_sha256"] != sha(summary) or sha(original) != CONTROL_QSF_SHA or
            sha(failure_path.read_bytes()) != HIP_FAILURES_SHA or rows != named["hip_failures"] or len(rows) != 55):
        raise ValueError("expected the exact da58770 paired fit, bound audit and complete HIP failure census")

    failed_bits, qualifiers = set(), set()
    for row in rows:
        if row["source"] != HIP_CLOCK or row["check"] != "setup" or float(row["slack_ns"]) >= 0:
            raise ValueError("an unexpected failure is outside the measured direct HIP setup census")
        logical = DUPLICATE.sub("", row["target"])
        if FABRIC_CAPTURE.fullmatch(logical):
            failed_bits.add(int(logical.rsplit("[", 1)[1][:-1]))
        else:
            qualifiers.add(logical)
    if len(failed_bits) != 39 or not all(0 <= bit < 256 for bit in failed_bits) or qualifiers != {RX_ERROR}:
        raise ValueError("unexpected shared HIP data or qualifier failures in the control")

    input_qsf = stable_qsf(fit_qsf) if fit_qsf is not None else original
    baseline, lines = original.decode().splitlines(), input_qsf.decode().splitlines()
    original_hip = hip_assignments(baseline)
    if (hip_assignments(lines) != original_hip or any(SHARED_DATA in line for line in lines) or
            any(lines.count(line) != 1 for line in original_hip)):
        raise ValueError("the fit input changed the verified HIP capture assignments")
    retired = {line for line, target in original_hip.items() if FABRIC_CAPTURE.fullmatch(target)}
    old_fixed = {location[2]: location[1] for line in baseline if line in retired and
                 (location := LOCATION.fullmatch(line))}
    if old_fixed.keys() != {f"pcie|application|rx_sample[{bit}]" for bit in (67, 103)}:
        raise ValueError("the old fixed HIP data captures differ from the verified donor sites")
    sites = [match[1] for line in lines if (match := LOCATION.fullmatch(line))]
    reused = {}
    for old, site in old_fixed.items():
        bit = int(old.rsplit("[", 1)[1][:-1])
        paths = named["hip_paths"][old]
        if (not named["pcie_capture_bindings"][old] or sites.count(site) != 1 or len(paths) != len(COVERAGE) or
                {(row["corner"], row["check"]) for row in paths} != COVERAGE or
                any(row["physical_site"] != site or row["ports"] != [f"rx_st_data[{bit}]"] or row["minimum_ns"] <= 0
                    for row in paths)):
            raise ValueError(f"the old fixed site for HIP data bit {bit} lacks exact positive same-bit timing")
        reused[f"{SHARED_DATA}[{bit}]"] = {"site": site, "control_endpoint": old,
                                          "control_minimum_ns": min(row["minimum_ns"] for row in paths)}

    policy = [assignment(f"{SHARED_DATA}[{bit}]") for bit in range(256)]
    if assignment(RX_ERROR) not in lines:
        policy.append(assignment(RX_ERROR))
    patch = ["", "# Capture each HIP receive data bit once at the PCIe boundary.",
             *(f"set_location_assignment {entry['site']} -to {{{target}}}" for target, entry in reused.items()), *policy]
    qsf = ("\n".join([line for line in lines if line not in retired] + patch) + "\n").encode()
    targets = {f"{SHARED_DATA}[{bit}]" for bit in failed_bits} | reused.keys() | qualifiers
    evidence = {"capture_profile": "shared-hip-rx", "parent_base_id": BASE,
                "failing_tsv_sha256": HIP_FAILURES_SHA, "named_audit_sha256": HIP_AUDIT_SHA,
                "control_fit_qsf_sha256": CONTROL_QSF_SHA, "overlay_input_qsf_sha256": sha(input_qsf),
                "previous_negative_data_bits": sorted(failed_bits), "capture_targets": sorted(targets),
                "shared_data_optimized_bits": 256, "retired_raw_capture_assignments": len(retired),
                "fixed_shared_data_sites": reused, "fit_qsf_sha256": sha(qsf)}
    return qsf, evidence


def stage(paired, output, signoff=None, fit_qsf=None):
    model, original = controls(paired)
    changes = sources(model)
    qsf, evidence = hip_overlay(paired, signoff, fit_qsf=fit_qsf) if signoff else (None, None)
    output.mkdir()
    for relative, data in changes.items():
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    proof = {"scope": "q116 shared hard HIP RX data source prototype", "parent_base_id": BASE,
             "physical_hardware": False, "routed_timing_verified": False,
             "control_source_sha256": {name: original[name] for name in changes},
             "candidate_source_sha256": {name: sha(data) for name, data in changes.items()},
             "intended_data_capture_instance": SHARED_DATA}
    if qsf is not None:
        (output / QSF).write_bytes(qsf)
        proof.update(fit_qsf_sha256=evidence["fit_qsf_sha256"], hip_fit_evidence=evidence)
    (output / "result.json").write_text(json.dumps(proof, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--signoff", type=Path, help="original routed da58770 signoff/p1 directory")
    parser.add_argument("--fit-qsf", type=Path, help="optional existing non-HIP fit-only overlay")
    args = parser.parse_args()
    if args.fit_qsf and not args.signoff:
        parser.error("--fit-qsf requires --signoff")
    stage(args.paired, args.output, args.signoff, args.fit_qsf.read_bytes() if args.fit_qsf else None)
