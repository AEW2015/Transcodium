#!/usr/bin/env python3
"""Apply the measured P2 transmit-priority split to the P1 AW candidate."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[2]
DONOR = HAWKEYE / "quartus/hevc-av1-1080p-native-lease-address-v6-aw-link"
NATIVE = Path("prepared/native_dma")
TX = NATIVE / "hawkeye_dma_native_tx.sv"
TRANSPORT = NATIVE / "hawkeye_payload_transport.sv"
TOP = Path("hawkeye_prores_av1_fit.sv")
MAILBOX = Path("hawkeye_native_dma_mailbox.sv")
HIP = Path("hawkeye_pcie_native_mailbox.sv")
PAYLOAD_WIRES = Path("hawkeye_payload_fit.svh")
BATCH = Path("prepared/emif/hawkeye_emif_batch.sv")


def digest(data):
    return sha256(data).hexdigest()


def replace(source, anchor, value):
    if source.count(anchor) != 1:
        raise ValueError(f"expected one matching RTL statement: {anchor}")
    return source.replace(anchor, value, 1)


def update(source, changes):
    for anchor, value in changes:
        source = replace(source, anchor, value)
    return source


def register_b_response(source):
    return update(source, [
        ("wire [INDEX_BITS-1:0] send_index = send[INDEX_BITS-1:0];",
         "wire [INDEX_BITS-1:0] send_index = send[INDEX_BITS-1:0];\n"
         "    wire [INDEX_BITS-1:0] next_b_index = send_index + 1'b1;"),
        ("    assign bvalid = state == ACKNOWLEDGE;\n"
         "    assign bresp = response_pool[send_index];\n"
         "    assign bid = id_pool[send_index];\n", ""),
        ("            verification_pending <= 0;", "            verification_pending <= 0;\n            bvalid <= 0;"),
        ("                        state <= ACKNOWLEDGE;",
         "                        // Read the first response as the fence retires.\n"
         "                        {bresp, bid} <= {response_pool[0], id_pool[0]};\n"
         "                        bvalid <= 1;\n"
         "                        state <= ACKNOWLEDGE;"),
        ("                ACKNOWLEDGE: if (bready) begin\n"
         "                    if (send + 1'b1 == count) begin\n"
         "                        count <= 0;\n"
         "                        collect_wait <= 0;\n"
         "                        state <= COLLECT;\n"
         "                    end else begin\n"
         "                        send <= send + 1'b1;\n"
         "                    end\n"
         "                end",
         "                ACKNOWLEDGE: if (bready) begin\n"
         "                    if (send + 1'b1 == count) begin\n"
         "                        count <= 0;\n"
         "                        collect_wait <= 0;\n"
         "                        bvalid <= 0;\n"
         "                        state <= COLLECT;\n"
         "                    end else begin\n"
         "                        // The next ID and status replace the accepted response.\n"
         "                        {bresp, bid} <= {response_pool[next_b_index], id_pool[next_b_index]};\n"
         "                        send <= send + 1'b1;\n"
         "                    end\n"
         "                end"),
    ])


def register_bar_ingress(source):
    return update(source, [
        ("wire bar_read = bar_header && (dw0[31:24] == 8'h00 || dw0[31:24] == 8'h20);\n"
         "    wire bar_write = bar_header && (dw0[31:24] == 8'h40 || dw0[31:24] == 8'h60);\n"
         "    assign mailbox_address = offset;\n"
         "    wire bulk_bar = offset >= 12'h400 && offset < 12'h500;\n"
         "    wire legacy_bar_write = bar_write && !block_legacy_dma;\n"
         "    assign mailbox_write = bar_write && (offset[11] || bulk_bar) && !reset && link_up && config_valid;\n"
         "    assign mailbox_writedata = payload;",
         "logic bar_read, bar_write;\n"
         "    logic [11:0] bar_offset;\n"
         "    logic [31:0] bar_payload;\n"
         "    logic [15:0] bar_requester;\n"
         "    logic [7:0] bar_tag;\n"
         "\n"
         "    // Decode posted writes and reads in one ordered stage. Other\n"
         "    // completion parsing still uses the original HIP capture.\n"
         "    always_ff @(posedge clk) begin\n"
         "        bar_read <= !reset && link_up && bar_header &&\n"
         "                    (dw0[31:24] == 8'h00 || dw0[31:24] == 8'h20);\n"
         "        bar_write <= !reset && link_up && bar_header &&\n"
         "                     (dw0[31:24] == 8'h40 || dw0[31:24] == 8'h60);\n"
         "        bar_offset <= offset;\n"
         "        bar_payload <= payload;\n"
         "        bar_requester <= dw1[31:16];\n"
         "        bar_tag <= dw1[15:8];\n"
         "    end\n"
         "    assign mailbox_address = bar_offset;\n"
         "    wire bulk_bar = bar_offset >= 12'h400 && bar_offset < 12'h500;\n"
         "    wire legacy_bar_write = bar_write && !block_legacy_dma;\n"
         "    assign mailbox_write = bar_write && (bar_offset[11] || bulk_bar) && !reset && link_up && config_valid;\n"
         "    assign mailbox_writedata = bar_payload;"),
        (".bar_write(legacy_bar_write), .offset(offset), .value(payload),",
         ".bar_write(legacy_bar_write), .offset(bar_offset), .value(bar_payload),"),
        ("completion_requester <= dw1[31:16];", "completion_requester <= bar_requester;"),
        ("completion_tag <= dw1[15:8];", "completion_tag <= bar_tag;"),
        ("completion_address <= offset[6:0];", "completion_address <= bar_offset[6:0];"),
        ("completion_local_data <= local_register_data(offset);",
         "completion_local_data <= local_register_data(bar_offset);"),
        ("completion_is_mailbox <= offset[11] || bulk_bar;", "completion_is_mailbox <= bar_offset[11] || bulk_bar;"),
        ("case (offset)\n                    12'h010: host_address[31:0] <= payload;\n"
         "                    12'h018: host_address[63:32] <= payload;\n"
         "                    12'h020: host_pattern <= payload;\n"
         "                    12'h028: if (payload == 1) begin",
         "case (bar_offset)\n                    12'h010: host_address[31:0] <= bar_payload;\n"
         "                    12'h018: host_address[63:32] <= bar_payload;\n"
         "                    12'h020: host_pattern <= bar_payload;\n"
         "                    12'h028: if (bar_payload == 1) begin"),
    ])


def transport_sources(project):
    pins = json.loads((DONOR / "directed/pins.json").read_text())["candidate"]
    transmitter = (DONOR / TX).read_bytes()
    if digest(transmitter) != pins[TX.as_posix()]:
        raise ValueError("the routed P2 transmit arbiter source changed")

    changes = {
        NATIVE / "hawkeye_dma_h2c.sv": [
            ("output logic read_valid,", "output logic read_valid, read_data_offer,"),
            ("wire online = link_up && bus_master && config_valid && requester_id == request_id;",
             "wire configured_owner = bus_master && config_valid && requester_id == request_id;\n"
             "    wire online = link_up && configured_owner;"),
            ("assign read_valid = state == REQUEST && online && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);",
             "assign read_data_offer = state == REQUEST && configured_owner && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);\n"
             "    assign read_valid = link_up && read_data_offer;"),
        ],
        NATIVE / "hawkeye_dma_h2c_top.sv": [
            ("output logic read_valid,", "output logic read_valid, read_data_offer,"),
            (".read_valid, .read_issue, .read_tlp,", ".read_valid, .read_data_offer, .read_issue, .read_tlp,"),
        ],
        NATIVE / "hawkeye_dma_c2h.sv": [
            ("output logic tx_valid, tx_sop, tx_eop,", "output logic tx_valid, tx_sop, tx_eop, tx_data_offer,"),
            ("wire online = config_valid && link_up && bus_master && request_id == requester_id;",
             "wire configured_owner = config_valid && bus_master && request_id == requester_id;\n"
             "    wire online = link_up && configured_owner;"),
            ("assign tx_valid = online && (state == SEND_FIRST || state == SEND_LAST || state == MARKER);",
             "assign tx_data_offer = configured_owner && (state == SEND_FIRST || state == SEND_LAST || state == MARKER);\n"
             "    assign tx_valid = link_up && tx_data_offer;"),
        ],
        NATIVE / "hawkeye_dma_c2h_top.sv": [
            ("output logic tx_valid, tx_sop, tx_eop,", "output logic tx_valid, tx_sop, tx_eop, tx_data_offer,"),
            (".tx_valid, .tx_sop, .tx_eop, .tx_issue,", ".tx_valid, .tx_sop, .tx_eop, .tx_data_offer, .tx_issue,"),
        ],
        TRANSPORT: [
            ("legacy_valid, legacy_sop, legacy_eop,", "legacy_valid, legacy_sop, legacy_eop, legacy_data_start,"),
            ("write_sop, write_eop;", "write_sop, write_eop;\n    logic read_data_offer, write_data_offer;"),
            (".read_valid, .read_issue, .read_tlp,", ".read_valid, .read_issue, .read_tlp, .read_data_offer,"),
            (".tx_valid(write_valid), .tx_sop(write_sop), .tx_eop(write_eop), .tx_issue(write_issue),",
             ".tx_valid(write_valid), .tx_sop(write_sop), .tx_eop(write_eop), .tx_issue(write_issue),\n"
             "        .tx_data_offer(write_data_offer),"),
            ("hawkeye_dma_native_tx native_tx (", "hawkeye_dma_native_tx #(.USE_RAW_PRIORITY(1'b1)) native_tx ("),
            (".legacy_valid, .legacy_sop, .legacy_eop,", ".legacy_valid, .legacy_sop, .legacy_eop, .legacy_data_start,"),
            (".h2c_valid(read_valid),", ".h2c_valid(read_valid), .h2c_data_offer(read_data_offer),"),
            (".c2h_valid(write_valid),", ".c2h_valid(write_valid), .c2h_data_offer(write_data_offer),"),
        ],
        MAILBOX: [
            ("output logic        tx_valid,", "output logic        tx_valid, tx_data_start,"),
            ("wire completion_offer = tx_allowed && completion_pending && !(sg_pending && !sg_sop);\n"
             "    wire sg_offer = tx_allowed && sg_pending && !completion_offer;\n"
             "    wire smoke_offer = tx_allowed && dma_packet && !completion_offer && !sg_offer;",
             "wire completion_candidate = completion_pending && !(sg_pending && !sg_sop);\n"
             "    wire sg_candidate = sg_pending && !completion_candidate;\n"
             "    wire smoke_candidate = dma_packet && !completion_candidate && !sg_candidate;\n"
             "    wire completion_offer = tx_allowed && completion_candidate;\n"
             "    wire sg_offer = tx_allowed && sg_candidate;\n"
             "    wire smoke_offer = tx_allowed && smoke_candidate;\n"
             "    assign tx_data_start = completion_candidate || (sg_candidate && sg_sop) || smoke_candidate;"),
        ],
        HIP: [
            ("output wire legacy_valid, legacy_sop, legacy_eop,",
             "output wire legacy_valid, legacy_sop, legacy_eop, legacy_data_start,"),
            (".tx_valid(legacy_valid),", ".tx_valid(legacy_valid), .tx_data_start(legacy_data_start),"),
        ],
        PAYLOAD_WIRES: [
            ("wire legacy_valid, legacy_sop, legacy_eop, legacy_issue, bulk_busy;",
             "wire legacy_valid, legacy_sop, legacy_eop, legacy_data_start, legacy_issue, bulk_busy;"),
            (".legacy_valid, .legacy_sop, .legacy_eop,", ".legacy_valid, .legacy_sop, .legacy_eop, .legacy_data_start,"),
        ],
        TOP: [
            (".legacy_eop(legacy_eop),", ".legacy_eop(legacy_eop),\n        .legacy_data_start(legacy_data_start),"),
        ],
    }
    result = {path: update((project / path).read_text(), replacements).encode() for path, replacements in changes.items()}
    result[TX] = transmitter
    return result


def stage(control, output, workspace, *, register_b=False, register_bar=False, register_duplicate=False):
    if register_duplicate and not register_b:
        raise ValueError("the directed duplicate-reduction proof uses the registered B candidate")
    qualify = run_path(str(HERE.parent / "qualify_timing_candidate.py"))
    qualify["stage"](control, output, workspace, Path("/workspace"), "p1", aw_match_hip=True)
    fit = output / "fit-project"
    prepared = json.loads((fit / "preparation.json").read_text())
    parent = json.loads((HERE / "aw-match-native-replay.json").read_text())["base_id"]
    if prepared["expected_base_id"] != parent:
        raise ValueError("expected the checked P1 AW and HIP placement candidate")

    sources = transport_sources(fit)
    if register_b:
        sources[BATCH] = register_b_response((fit / BATCH).read_text()).encode()
    if register_duplicate:
        from stage_duplicate_match import candidate
        sources[BATCH] = candidate(sources[BATCH])
        proof = json.loads((HERE / "registered-duplicate-comparison.json").read_text())
        if digest(sources[BATCH]) != proof["candidate_sha256"]:
            raise ValueError("the staged duplicate reduction differs from the directed EMIF proof")
    if register_bar:
        sources[MAILBOX] = register_bar_ingress(sources[MAILBOX].decode()).encode()
    preimage = {"parent": parent, "tx_priority_sources": {path.as_posix(): digest(data) for path, data in sources.items()}}
    base = digest(json.dumps(preimage, sort_keys=True, separators=(",", ":")).encode())
    for directory in (fit, output / "model-project"):
        manifest_path = directory / "preparation.json"
        manifest = json.loads(manifest_path.read_text())
        for path, data in sources.items():
            current = (directory / path).read_bytes()
            if digest(current) != prepared["direct_files"][path.as_posix()]:
                raise ValueError(f"unexpected original P1 source: {path}")
            if path == TOP:
                data = replace(data.decode(), parent, base).encode()
            (directory / path).write_bytes(data)
            manifest["direct_files"][path.as_posix()] = digest(data)
        manifest.update(expected_base_id=base, predecessor_base_id=parent, base_id_preimage=preimage)
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    print(base)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for argument in ("control", "output", "workspace"):
        parser.add_argument(argument, type=lambda value: Path(value).resolve())
    parser.add_argument("--register-b", action="store_true", help="also prefetch the ordered EMIF B responses")
    parser.add_argument("--register-bar", action="store_true", help="also register the native BAR command fields")
    parser.add_argument("--register-duplicate", action="store_true", help="register the Bank A duplicate reduction")
    args = parser.parse_args()
    stage(args.control, args.output, args.workspace, register_b=args.register_b, register_bar=args.register_bar,
          register_duplicate=args.register_duplicate)
