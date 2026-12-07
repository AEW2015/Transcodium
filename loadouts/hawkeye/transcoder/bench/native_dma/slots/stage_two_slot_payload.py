#!/usr/bin/env python3
"""Assemble a source-only duplex payload project from isolated HawkEye donors."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
import shutil


HERE = Path(__file__).resolve().parent
PROJECT = "hawkeye_prores_av1_fit"
SOURCE_KINDS = {"SYSTEMVERILOG_FILE", "VERILOG_FILE", "VHDL_FILE", "QIP_FILE", "SDC_FILE"}


def change(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"expected one occurrence of {old!r} in donor")
    return text.replace(old, new, 1)


def replacements(text, edits):
    for old, new in edits:
        text = change(text, old, new)
    return text


def dma_mailbox(text):
    start = text.index("                            8'h64, 8'h65: if")
    end = text.index("                            8'h66, 8'h67:", start)
    text = text[:start] + """                            8'h64, 8'h65: if (release_common &&
                                              (!dma_claimed[selected_stream] || dma_release_accepted)) begin
                                              output_release_valid[selected_stream] <= 1;
                                              lease_valid[selected_stream] <= 0;
                                              dma_claimed[selected_stream] <= 0;
                                              exact_release_words[selected_stream] <= 0;
                                          end else response_error <= 1;
""" + text[end:]
    return replacements(text, [
        ("    input logic [1:0] bulk_block,", """    input logic [1:0] bulk_block,
    input logic [1:0][1:0] dma_slot_block, dma_input_tainted,
    output logic [1:0][1:0] dma_input_free,
    input logic [1:0] dma_capture_claim,
    output logic dma_release_req, dma_release_bank,
    output hawkeye_frame_pkg::frame_tag_t dma_release_tag,
    input logic dma_release_accepted, dma_upload_publish,
    input logic [1:0] dma_upload_target,
    input logic [31:0] dma_upload_bytes,"""),
        ("    logic [1:0] lease_valid;", """    logic [1:0] lease_valid, dma_claimed;
    logic [3:0] dma_has_packet;
    logic [3:0][31:0] dma_packet_bytes;
    wire [3:0] block_bits = dma_slot_block;
    wire [3:0] taint_bits = dma_input_tainted;
    wire [1:0][31:0] staged_input_bytes;"""),
        ("    wire memory_allowed = !bulk_block[bank]", """    wire memory_blocked = HOST_SLOT_MODE ?
        block_bits[{bank, request_write ? slot : leased_slot[bank]}] : bulk_block[bank];
    wire memory_allowed = !memory_blocked"""),
        ("    wire [1:0] release_word = request_address[1:0];", """    wire [1:0] release_word = request_address[1:0];
    wire [1:0] staged_target = {selected_stream, staged_slot[selected_stream]};
    wire staged_available = HOST_SLOT_MODE ?
        !block_bits[staged_target] && !taint_bits[staged_target] &&
        (!dma_has_packet[staged_target] || dma_packet_bytes[staged_target] == staged_input_bytes[selected_stream]) :
        !bulk_block[selected_stream];
    wire release_common = request_write && lease_valid[selected_stream] && !isolated &&
        (HOST_SLOT_MODE ? (!block_bits[{selected_stream, leased_slot[selected_stream]}] &&
                          request_data == 1 && (&exact_release_words[selected_stream]) &&
                          exact_release_tag[selected_stream] == output_release_tag[selected_stream]) :
                          !bulk_block[selected_stream]);
    assign dma_release_req = HOST_SLOT_MODE && request_valid && request_ready && request_address[7:1] == 7'h32 &&
                             release_common && dma_claimed[selected_stream];
    assign dma_release_bank = selected_stream;
    assign dma_release_tag = output_release_tag[selected_stream];"""),
        ("        assign staged_slot[lane] = staged.tag.sequence_id[0];",
         "        assign staged_slot[lane] = staged.tag.sequence_id[0];\n"
         "        assign staged_input_bytes[lane] = staged.input_length;"),
        ("""            assign free_mask[lane][index] = HOST_SLOT_MODE && ACTIVE_STREAMS[lane] && !isolated &&
                !bulk_block[lane] && input_slot_free[lane][index] &&
                !(command_valid[lane] && staged_slot[lane] == 1'(index));""",
         """            assign dma_input_free[lane][index] = HOST_SLOT_MODE && ACTIVE_STREAMS[lane] && !isolated &&
                input_slot_free[lane][index] && !(command_valid[lane] && staged_slot[lane] == 1'(index));
            assign free_mask[lane][index] = dma_input_free[lane][index] && !dma_slot_block[lane][index];"""),
        ("                lease_valid[lane] <= 1;", """                lease_valid[lane] <= 1;
                dma_claimed[lane] <= 0;"""),
        ("            lease_valid <= 0;", """            lease_valid <= 0;
            dma_claimed <= 0;
            dma_has_packet <= 0;
            dma_packet_bytes <= 0;"""),
        ("            if (response_valid && response_ready)", """            dma_claimed <= dma_claimed | dma_capture_claim;
            if (dma_upload_publish) begin
                dma_has_packet[dma_upload_target] <= 1;
                dma_packet_bytes[dma_upload_target] <= dma_upload_bytes;
            end
            if (response_valid && response_ready)"""),
        ("if (!request_write || isolated || bulk_block[release_stream] || !lease_valid[release_stream])",
         "if (!request_write || isolated || block_bits[{release_stream, leased_slot[release_stream]}] ||\n"
         "                            !lease_valid[release_stream])"),
        ("8'h60, 8'h61: if (request_write && !bulk_block[selected_stream] && command_ready[selected_stream] &&",
         "8'h60, 8'h61: if (request_write && staged_available && command_ready[selected_stream] &&"),
        ("                    if (!memory_response_error)\n                        address_register <= address_register + 64'd4;",
         """                    if (!memory_response_error) begin
                        address_register <= address_register + 64'd4;
                        if (memory_request_write)
                            dma_has_packet[{memory_request_bank, slot}] <= 0;
                    end"""),
    ])


def dma_transport(text):
    first = text.index("    hawkeye_dma_ownership ownership (")
    last = text.index("    hawkeye_dma_native_tx native_tx (", first)
    text = text[:first] + """    wire [1:0] healthy_banks;
    hawkeye_dma_slot_control slot_control (
        .core_clk, .control_clk, .reset_n, .legacy_idle,
        .h2c_reserve, .h2c_bank, .h2c_slot, .h2c_length(upload_length),
        .h2c_release, .h2c_release_ok, .h2c_granted, .h2c_released,
        .c2h_reserve, .c2h_bank, .c2h_tag, .c2h_release, .c2h_release_ok,
        .c2h_granted, .c2h_released, .c2h_slot, .c2h_length(result_length),
        .core_idle, .core_fault(), .acquire_enable, .isolated, .active_banks(active_banks & healthy_banks),
        .control_persona_epoch, .control_stream_epoch, .input_slot_free, .lease_valid, .lease_length, .lease_tag,
        .host_release, .host_release_bank, .host_release_tag, .host_release_accepted,
        .upload_publish, .upload_publish_target, .upload_publish_bytes, .input_tainted,
        .dma_slot_block, .capture_claim, .control_dma_idle(control_idle)
    );
""" + text[last:]
    return replacements(text, [
        ("// Flat one-slot codec transport with explicit static ownership and native TX.",
         "// Opt-in two-slot codec transport with the native packet engines."),
        ("""    input logic control_idle, control_request_valid, isolated,
    input logic [1:0] upload_available, lease_valid,""",
         """    input logic acquire_enable, isolated,
    input logic [1:0] active_banks, lease_valid,
    input logic [3:0] input_slot_free,
    input logic [31:0] control_persona_epoch,
    input logic [1:0][31:0] control_stream_epoch,"""),
        ("    output logic [1:0] bulk_block, base_bridge_idle,", """    input logic host_release, host_release_bank,
    input hawkeye_frame_pkg::frame_tag_t host_release_tag,
    output logic host_release_accepted, upload_publish,
    output logic [1:0] upload_publish_target, capture_claim,
    output logic [31:0] upload_publish_bytes,
    output logic [3:0] input_tainted, dma_slot_block,
    output logic control_idle, core_idle,
    output logic [1:0] base_bridge_idle,"""),
        ("    frame_tag_t c2h_tag;", """    logic h2c_release_ok, c2h_release_ok, c2h_slot;
    logic [31:0] upload_length;
    frame_tag_t c2h_tag;"""),
        ("    assign bulk_busy = h2c_busy || c2h_busy;", "    assign bulk_busy = h2c_busy || c2h_busy || !core_idle;"),
        ("    hawkeye_dma_h2c_top bulk_upload (", "    hawkeye_dma_h2c_top #(.DUAL_SLOT(1'b1)) bulk_upload ("),
        ("    hawkeye_dma_c2h_top bulk_download (", "    hawkeye_dma_c2h_top #(.DUAL_SLOT(1'b1)) bulk_download ("),
        (".release_valid(h2c_release), .release_ok(), .release_ready(h2c_released), .release_length(),",
         ".release_valid(h2c_release), .release_ok(h2c_release_ok), .release_ready(h2c_released),\n"
         "        .release_length(upload_length),"),
        (".reserve_ready(c2h_granted), .reserve_slot(1'b0), .reserve_length(result_length),",
         ".reserve_ready(c2h_granted), .reserve_slot(c2h_slot), .reserve_length(result_length),"),
        (".release_valid(c2h_release), .release_ready(c2h_released),",
         ".release_valid(c2h_release), .release_ready(c2h_released), .release_ok(c2h_release_ok),"),
        ("""        hawkeye_dma_bank_mux arbitration (
            .clk(memory_clk[bank]), .reset_n(memory_reset_n[bank]), .bridge_idle(bridge_idle[bank]),""",
         r"""        wire arbiter_idle, arbiter_fault;
        (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
        logic [1:0] fault_sync = 0;
        always_ff @(posedge control_clk or negedge reset_n) begin
            if (!reset_n) fault_sync <= 0;
            else fault_sync <= {fault_sync[0], arbiter_fault};
        end
        assign healthy_banks[bank] = !fault_sync[1];
        assign base_bridge_idle[bank] = bridge_idle[bank] && arbiter_idle;
        hawkeye_dma_bank_arbiter arbitration (
            .clk(memory_clk[bank]), .reset_n(memory_reset_n[bank]), .idle(arbiter_idle), .protocol_fault(arbiter_fault),"""),
        ("""            .base_bridge_idle(base_bridge_idle[bank]), .bridge_request(bridge_request[bank]),
            .bridge_response(bridge_response[bank])""",
         """            .memory_request(bridge_request[bank]), .memory_response(bridge_response[bank])"""),
    ])


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def stage(pio, dma, emif, output):
    if pio.parent != output.parent:
        raise ValueError("output must be a sibling of the PIO donor")
    manifest = json.loads((pio / "preparation.json").read_text())
    for filename, expected in manifest["direct_files"].items():
        if digest(pio / filename) != expected:
            raise ValueError(f"PIO donor artifact differs from its manifest: {filename}")
    output.mkdir()
    for path in pio.iterdir():
        if path.suffix in {".sv", ".svh", ".qsf", ".qpf", ".sdc"} and path.is_file():
            shutil.copy2(path, output / path.name)
    shutil.copytree(pio / "prepared/starter", output / "prepared/starter")
    shutil.copytree(emif / "prepared/emif", output / "prepared/emif")
    shutil.copytree(pio / "codec-rtl", output / "codec-rtl")
    native_source = dma / "prepared/native_dma"
    native = output / "prepared/native_dma"
    native.mkdir()
    native_names = ["hawkeye_dma_c2h", "hawkeye_dma_c2h_top", "hawkeye_dma_h2c", "hawkeye_dma_h2c_bar",
                    "hawkeye_dma_h2c_top", "hawkeye_dma_native_tx", "hawkeye_dma_write_cdc", "hawkeye_payload_transport"]
    for name in native_names:
        shutil.copy2(native_source / f"{name}.sv", native)
    for name in ("hawkeye_dma_bank_arbiter", "hawkeye_dma_slot_reservation",
                 "hawkeye_dma_slot_cdc_channel", "hawkeye_dma_slot_control"):
        shutil.copy2(HERE / f"{name}.sv", native)
    transport = native / "hawkeye_payload_transport.sv"
    transport.write_text(dma_transport(transport.read_text()))
    c2h = native / "hawkeye_dma_c2h_top.sv"
    c2h.write_text(replacements(c2h.read_text(), [
        ("    output logic release_valid,", "    output logic release_valid, release_ok,"),
        ("    assign release_valid = state == RELEASE;",
         "    assign release_valid = state == RELEASE;\n    assign release_ok = final_status == 0;"),
    ]))
    mailbox = output / "hawkeye_control_mailbox.sv"
    mailbox.write_text(dma_mailbox(mailbox.read_text()))
    shutil.copy2(HERE / "hawkeye_payload_two_slot_fit.svh", output / "hawkeye_payload_fit.svh")
    top = output / f"{PROJECT}.sv"
    top_text = replacements(top.read_text(), [
        ("{pcie_idle_sync[0], pcie_legacy_dma_idle};", "{pcie_idle_sync[0], pcie_legacy_dma_idle && core_slot_idle};"),
        ("assign dma_idle = host_idle && pcie_idle_sync[1] && !(|bulk_block);",
         "assign dma_idle = host_idle && pcie_idle_sync[1] && control_slot_idle && !(|bulk_block);"),
    ])
    base_id_pattern = r"(?<=BASE_ID = 256'h)[0-9a-f]{64}"
    top_text, matches = re.subn(base_id_pattern, "0" * 64, top_text)
    if matches != 1:
        raise ValueError("expected a single board base identity")
    top.write_text(top_text)
    qsf = output / f"{PROJECT}.qsf"
    qsf_text = qsf.read_text()
    new_files = [*sorted(native.glob("*.sv")), output / "prepared/emif/hawkeye_pr_read_buffer.sv"]
    for path in new_files:
        relative = path.relative_to(output)
        line = f'set_global_assignment -name SYSTEMVERILOG_FILE "{relative}"'
        if line not in qsf_text:
            qsf_text += line + "\n"
    qsf.write_text(qsf_text)
    sdc = output / "codec_fit.sdc"
    cdc_sdc = (HERE.parent / "hawkeye_payload_cdc.sdc").read_text()
    cdc_sdc = change(cdc_sdc, "{ownership_cdc} $source $target dst_clock_period 1",
                     "{crossing} $source $target dst_clock_period 2")
    sdc.write_text(sdc.read_text() + "\n" + cdc_sdc)

    files = {f"{PROJECT}.qpf", f"{PROJECT}.qsf", "codec_fit_jtag_mailbox.svh", "hawkeye_payload_fit.svh"}
    for line in qsf_text.splitlines():
        if line.startswith("set_global_assignment -name "):
            values = shlex.split(line)
            if values[2] in SOURCE_KINDS:
                files.add(values[3])
    direct = {name: digest(output / name) for name in sorted(files)}
    fingerprint = sha256(json.dumps(direct, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    top.write_text(re.sub(base_id_pattern, fingerprint, top_text))
    direct[top.name] = digest(top)
    manifest.update(scope="source-only flat two-slot native payload and PIO", native_dma_donor=str(dma),
                    emif_donor=str(emif), pio_donor=str(pio), direct_files=direct, expected_base_id=fingerprint,
                    quartus_fit_status="not run", legacy_bulk_enabled=True)
    (output / "preparation.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(output, fingerprint)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pio", "dma", "emif", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    stage(args.pio.resolve(strict=True), args.dma.resolve(strict=True), args.emif.resolve(strict=True), args.output.resolve())


if __name__ == "__main__":
    main()
