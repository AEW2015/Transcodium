#!/usr/bin/env python3
"""Split two fitted capture paths without changing their latency."""

from argparse import ArgumentParser
import json
from pathlib import Path

from replay_wide_av1_transport import replace
from stage_p1_wide_av1 import paired_sources, sha


BASE = "f49cd40b0740a10f9d8fc1098ea36bfd285bbd63bd48e1b6bbd9835cedd8b559"
STA_SHA = "58b7514b15286a9bef089d7fff605fed66111d30ab1a7c6a006a78579dd5be2c"
ADDRESS = "codec-rtl/prores_two_slot_lane.sv"
PAYLOAD = "prepared/native_dma/hawkeye_payload_transport.sv"
CONTROL = {
    ADDRESS: "e3844af08f0b78ce1a3657ae9158c15b2e238a20088efd4259812f1c81853103",
    PAYLOAD: "e1a013e300d69311262aaecd77b7108d166b2500a071a529b914c7aa44ebb871",
}

READ_ADDRESS = "    assign araddr = DDR_BASE + ({31'd0, stage_araddr} - DONOR_BASE);"
READ_OFFSET = """    // The donor base is 8'h81 above the unchanged 25 address bits.
    // Compute the sign extension separately from the seven low group bits.
    // Keep underflow visible to the existing address checks.
    function automatic logic [63:0] native_read_offset(input logic [32:0] address);
        logic [6:0] group_bits;
        logic lower_group_zero, negative;
        group_bits = address[31:25];
        lower_group_zero = group_bits == 0;
        negative = !address[32] || lower_group_zero;
        return {{31{negative}}, address[32] ~^ lower_group_zero, group_bits - 7'd1, address[24:0]};
    endfunction
"""

RX_CONTROL = """    always_ff @(posedge core_clk) begin
        rx_sample_valid <= reset_n && rx_valid;
        {rx_sample_sop, rx_sample_error} <= {rx_sop, rx_error};
    end"""
RX_CAPTURE = """    // Capture the raw HIP valid pin before applying the sampled local reset.
    (* preserve, dont_retime *) logic rx_valid_q;
    logic rx_valid_reset_q;
    assign rx_sample_valid = rx_valid_q && rx_valid_reset_q;
    always_ff @(posedge core_clk) begin
        rx_valid_q <= rx_valid;
        rx_valid_reset_q <= reset_n;
        {rx_sample_sop, rx_sample_error} <= {rx_sop, rx_error};
    end"""


def sources(model):
    original = {path: (model / path).read_bytes() for path in CONTROL}
    if {path: sha(data) for path, data in original.items()} != CONTROL:
        raise ValueError("expected the exact f49 Bank A and receive capture sources")
    address = replace(original[ADDRESS].decode(), READ_ADDRESS,
                      READ_OFFSET + """    if (DDR_BASE == 0) begin : native_read_address
        assign araddr = native_read_offset(stage_araddr);
    end else begin : rebased_read_address
""" + "    " + READ_ADDRESS + """
    end""")
    payload = replace(original[PAYLOAD].decode(), RX_CONTROL, RX_CAPTURE)
    return {ADDRESS: address.encode(), PAYLOAD: payload.encode()}


def stage(paired, output):
    base, _, _ = paired_sources(paired)
    report = paired / "fit-project/output_files/hawkeye_prores_av1_fit.sta.rpt"
    content = report.read_bytes()
    if base != BASE or sha(content) != STA_SHA:
        raise ValueError("expected the exact f49 routed TimeQuest result")
    for target, pin in ((b"payload_dma|rx_sample_valid", b"|wys|rx_st_valid[0]"),
                        (b"ddr|a_address_buffer|head[57]", b"|ar|queue|memory_rtl_0|auto_generated|ram_block")):
        start = content.index(b"; To Node                         ; " + target)
        end = content.index(b"; Data Required Path", start)
        if pin not in content[start:end]:
            raise ValueError(f"missing routed launch witness for {target.decode()}")

    changes = sources(paired / "model-project")
    if changes != sources(paired / "fit-project"):
        raise ValueError("the two staged source decks disagree")
    output.mkdir(mode=0o700)
    for name, source in changes.items():
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(source)
    result = {
        "scope": "Native Bank A read-address translation and PCIe valid source overlay",
        "parent_base_id": base,
        "physical_hardware": False,
        "routed_timing_verified": False,
        "control_sta_sha256": STA_SHA,
        "control_source_sha256": CONTROL,
        "candidate_source_sha256": {name: sha(source) for name, source in changes.items()},
        "measured_f49_setup_ns": {"ddr|a_address_buffer|head[57]": -0.057, "payload_dma|rx_sample_valid": -0.091},
        "intended_valid_capture": "payload_dma|rx_valid_q",
        "expected_same_input_to_output_cycles": True,
    }
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    stage(args.paired, args.output)
