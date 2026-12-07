#!/usr/bin/env python3
"""Stage physical HawkEye fits with the real codec lanes and a shared PR seam."""

import argparse
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace
import xml.etree.ElementTree as ET

from prepare_codec_emif import AXI_PORTS, instance, prepare as prepare_ddr
from prepare_native_mailbox import prepare_mailbox_native
from prepare_pr_probe import format_rectangle, rectangle
from prepare_static_probe import compose as prepare_probes, top_ports
from pr_manifest import digest


HERE = Path(__file__).resolve().parent
PROJECT = "hawkeye_prores_av1_fit"
PCM_PERSONA_IDS = {("prores", "avc"): 3, ("prores", "hevc"): 4, ("avc", "avc"): 6,
                   ("avc", "hevc"): 7, ("hevc", "avc"): 8, ("hevc", "hevc"): 9}
PR_PORT_MAP = {
    "clk": "clk_125m", "nreset": "pr_nreset", "avmm_slave_address": "pr_address", "avmm_slave_read": "pr_read",
    "avmm_slave_write": "pr_write", "avmm_slave_writedata": "pr_writedata", "avmm_slave_readdata": "pr_readdata",
    "avmm_slave_waitrequest": "pr_waitrequest",
}
PR_CLOCK_PORT_MAP = {"refclk": "clk_125m", "rst": "!(&pr_pll_startup)", "outclk_0": "pr_clk",
                     "locked": "pr_clock_locked"}


def qsf_files(directory, project):
    lines = (directory / f"{project}.qsf").read_text(encoding="utf-8").splitlines()
    entries = {}
    for line in lines:
        match = re.fullmatch(r'set_global_assignment -name ((?:SYSTEMVERILOG|VERILOG|QIP)_FILE) "?(.*?)"?', line)
        if match:
            assignment, relative = match.groups()
            entries[(directory / relative).resolve(strict=True)] = assignment
    return lines, entries


def validate_ip(directory, name, port_map):
    ip_root = directory.resolve(strict=True) / name
    qip = (ip_root / f"{name}.qip").resolve(strict=True)
    wrapper = ip_root / "synth" / f"{name}.v"
    if not wrapper.is_file():
        wrapper = wrapper.with_suffix(".sv")
    ports = top_ports(wrapper.read_text(encoding="utf-8"), name)
    if ports.keys() != port_map.keys():
        raise ValueError(f"unexpected {name} ports: {ports.keys()}")
    return qip


def validate_pr_clock(directory):
    metadata = ET.parse(directory / "hawkeye_pr_iopll.ip")
    rates = {interface.findtext("{*}name"): int(rate.findtext("{*}value"))
             for interface in metadata.iterfind(".//{*}busInterface")
             if (rate := interface.find("{*}parameters/{*}parameter[@parameterId='clockRate']")) is not None}
    if rates.get("refclk") != 125_000_000 or rates.get("outclk0") != 62_500_000:
        raise ValueError(f"expected a 125 MHz input and 62.5 MHz PR output, found {rates}")


def codec_sources(directory):
    manifest = json.loads((directory / "build-inputs.json").read_text(encoding="utf-8"))
    sources = {path.name: digest(path) for path in (directory / "sources").iterdir()}
    if sources != manifest["built_sources"]:
        raise ValueError("codec sources no longer match the replay build receipt")
    return [directory / "sources" / name for name in sorted(sources)
            if Path(name).suffix in {".sv", ".v"} and not name.endswith("_test_top.sv")]


def hevc_sources(receipt):
    manifest = json.loads(receipt.read_text(encoding="utf-8"))
    if manifest["codec"] != "hevc":
        raise ValueError("the second persona needs a verified HEVC lane replay receipt")
    sources = []
    shared = {"hawkeye_frame_pkg.sv", "codec_lane_control.sv", "hevc_av1_persona_lane.sv"}
    for name, expected_digest in manifest["local_sources"].items():
        if Path(name).suffix not in {".sv", ".v"} or Path(name).name == "prores_lane_sim.sv":
            continue
        path = Path(name).resolve(strict=True)
        if digest(path) != expected_digest:
            raise ValueError(f"HEVC replay source no longer matches the receipt: {path}")
        if path.name not in shared:
            sources.append(path)
    cabac = next(path for path in sources if path.name == "hevc_cabac_ctu_stream.sv")
    return sources, cabac.with_name("hevc_cabac_tables.svh").resolve(strict=True)


def standalone_sources(receipt, fallback):
    data = json.loads(receipt.read_text(encoding="utf-8"))
    sources = []
    for name, expected in data["sources"].items():
        path = Path(name)
        if path.suffix not in {".sv", ".v"} or path.name in {"prores_lane_sim.sv", "hawkeye_frame_pkg.sv"}:
            continue
        if digest(path) != expected and fallback:
            path = fallback / path.name
        if digest(path) != expected:
            raise ValueError(f"standalone replay source no longer matches the receipt: {path}")
        sources.append(path)
    return sources


def stage_standalone_sources(out, receipt, output_codec, source_paths):
    snapshot = out / "route-rtl"
    snapshot.mkdir()
    assets = []
    if (receipt.parent / "avc_intra_pcm_headers.svh").is_file():
        assets.append("avc_intra_pcm_headers.svh")
    if output_codec == "hevc":
        assets.extend(("header.hex", "prefixes.hex"))
    asset_paths = {receipt.parent / name: snapshot / name for name in assets}
    for path in source_paths:
        if path.name == "hevc_cabac_ctu_stream.sv":
            header = path.with_name("hevc_cabac_tables.svh")
            asset_paths[header] = snapshot / header.name
        if path.name == "av1_dc_gop1440.sv":
            rom = path.with_name("rect-dc-q60.hex")
            encoder_receipt = json.loads(path.with_name("result.json").read_text(encoding="utf-8"))
            if digest(rom) != encoder_receipt["stage_sources"][str(rom)]:
                raise ValueError("1440p rectangular DC ROM differs from the verified encoder")
            asset_paths[rom] = snapshot / rom.name
    for source, target in asset_paths.items():
        target.write_bytes(source.read_bytes())
    staged = []
    for source in source_paths:
        target = snapshot / source.name
        text = source.read_text(encoding="utf-8")
        for original, copy in asset_paths.items():
            text = text.replace(str(original), str(copy.relative_to(out)))
            if original.name == "rect-dc-q60.hex":
                text = text.replace(f'"{original.name}"', f'"{copy.relative_to(out)}"')
        with target.open("x", encoding="utf-8") as stream:
            stream.write(text)
        staged.append(target)
    return staged, list(asset_paths.values())


def memory_binding(ddr_ports, board_ports, host_mailbox):
    declarations = []
    connections = {}
    for name, declaration in ddr_ports.items():
        if name.startswith(("a_", "b_")) and any(name[2:] == signal for signal in AXI_PORTS):
            bank, signal = name.split("_", 1)
            width = declaration.split(" wire", 1)[1]
            declarations.append(f"    wire{width} mem_{name}, slot_{name};")
            # Only these single-bit channels admit/retire a transaction.
            handshakes = {"awvalid", "awready", "wvalid", "wready", "bvalid", "bready",
                          "arvalid", "arready", "rvalid", "rready"}
            suffix = f" & !{bank}_isolated" if signal in handshakes else ""
            if host_mailbox:
                if declaration.startswith("input"):
                    declarations.append(f"    assign persona_request_{bank}.{signal} = slot_{name}{suffix};")
                    declarations.append(f"    assign mem_{name} = bridge_request_{bank}.{signal};")
                else:
                    declarations.append(f"    assign bridge_response_{bank}.{signal} = mem_{name};")
                    declarations.append(f"    assign slot_{name} = persona_response_{bank}.{signal}{suffix};")
            elif declaration.startswith("input"):
                declarations.append(f"    assign mem_{name} = slot_{name}{suffix};")
            else:
                declarations.append(f"    assign slot_{name} = mem_{name}{suffix};")
            connections[name] = f"mem_{name}"
        else:
            if name == "memory_run":
                connections[name] = "fit_reset_n"
                continue
            if name.startswith(("a_", "b_")) and name[2:] in {
                "memory_clk", "memory_reset_n", "memory_ready", "cal_failed", "idle",
            }:
                declarations.append(f"    wire {name};")
            else:
                board_ports[name] = declaration
            connections[name] = name
    memory_wires = "\n".join(declarations) + "\n"
    memory_instances = instance("hawkeye_codec_emif", "ddr", connections)
    if host_mailbox:
        for index, bank in enumerate(("a", "b")):
            memory_wires = f'''    hawkeye_mem_pkg::mem_request_t persona_request_{bank}, bridge_request_{bank};
    hawkeye_mem_pkg::mem_response_t persona_response_{bank}, bridge_response_{bank};
''' + memory_wires
            host = {"clk": f"{bank}_memory_clk", "reset_n": f"{bank}_memory_reset_n", "bridge_idle": f"{bank}_idle"}
            for field in ("persona_request", "persona_response", "bridge_request", "bridge_response"):
                host[field] = f"{field}_{bank}"
            for field in ("request_valid", "request_ready", "request_write", "request_address", "request_data",
                          "response_valid", "response_ready", "response_error", "response_data"):
                host[field] = f"bank_{field}[{index}]"
            memory_instances += instance("hawkeye_host_emif_port", f"{bank}_host_arbiter", host)
    return memory_wires, memory_instances


def lane_binding(bank, lane, streams, decoder, geometry=None):
    base = 0 if lane == 0 else 0x40000000
    memory_inputs = {name for name, declaration in AXI_PORTS.items() if declaration.startswith("input")}
    if lane >= streams:
        tied = "".join(f"    assign slot_{bank}_{name} = '0;\n" for name in sorted(memory_inputs))
        return tied + f'''    assign persona_idle[{lane}] = 1'b1;
    assign persona_command_ready[{lane}] = 1'b0;
    assign persona_result_valid[{lane}] = 1'b0;
    assign persona_result[{lane}] = '0;
    assign recovery_required[{lane}] = 1'b0;
'''
    binding = {
        "clk": "clk_125m", "memory_clk": f"{bank}_memory_clk", "reset": "persona_reset",
        "memory_ready": f"{bank}_memory_ready", "quiesce": "persona_quiesce",
        "quiesced": f"persona_idle[{lane}]", "recovery_required": f"recovery_required[{lane}]",
        "command": f"persona_command[{lane}]", "command_valid": f"persona_command_valid[{lane}]",
        "command_ready": f"persona_command_ready[{lane}]", "force_keyframe": f"force_keyframe[{lane}]",
        "result": f"persona_result[{lane}]", "result_valid": f"persona_result_valid[{lane}]",
        "release_valid": f"persona_release_valid[{lane}]", "release_tag": f"persona_release_tag[{lane}]",
    }
    binding.update({name: f"slot_{bank}_{name}" for name in AXI_PORTS})
    entity = f"{decoder}_persona_lane" if decoder.endswith("_pcm") else f"{decoder}_av1_persona_lane"
    extra = ""
    if geometry:
        entity = "hevc_geometry_persona_lane"
        extra = f", .NATIVE_UHD(1'b{int(geometry['geometry'] == 'uhd')}), .READ_WINDOW({geometry['surface_read_window']})"
        if geometry.get("encoder_input_bytes") == 8:
            extra += ", .PIXEL_BYTES(8)"
    return instance(entity, f"persona_{bank}", binding, f" #(.DDR_BASE(64'h{base:016x}){extra})")


def persona_ports():
    ports = {
        "clk_125m": "input wire", "persona_reset": "input wire", "persona_quiesce": "input wire",
        "persona_idle": "output wire [1:0]", "recovery_required": "output wire [1:0]",
        "persona_command": "input wire [1:0][$bits(hawkeye_frame_pkg::frame_command_t)-1:0]",
        "persona_command_valid": "input wire [1:0]", "persona_command_ready": "output wire [1:0]",
        "force_keyframe": "input wire [1:0]",
        "persona_result": "output wire [1:0][$bits(hawkeye_frame_pkg::persona_result_t)-1:0]",
        "persona_result_valid": "output wire [1:0]", "persona_release_valid": "input wire [1:0]",
        "persona_release_tag": "input wire [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0]",
        "identity_valid": "output logic", "identity_persona_id": "output logic [31:0]",
    }
    for bank in ("a", "b"):
        for signal in ("memory_clk", "memory_ready"):
            ports[f"{bank}_{signal}"] = "input wire"
        for name, declaration in AXI_PORTS.items():
            direction, data_type = declaration.split(" ", 1)
            opposite = "input" if direction == "output" else "output"
            ports[f"slot_{bank}_{name}"] = f"{opposite} {data_type}"
    return ports


def write_persona(out, decoder, identity, streams, geometry=None):
    entity = f"hawkeye_{decoder}_persona"
    filename = out / f"{entity}.sv"
    ports = ",\n".join(f"    {declaration} {name}" for name, declaration in persona_ports().items())
    source = f"module {entity} (\n{ports}\n);\n"
    source += f'''    always_ff @(posedge clk_125m) begin
        identity_valid <= !persona_reset;
        identity_persona_id <= persona_reset ? 32'd0 : 32'd{identity};
    end
'''
    for lane, bank in enumerate(("a", "b")):
        source += lane_binding(bank, lane, streams, decoder, geometry)
    filename.write_text(source + "endmodule\n", encoding="utf-8")
    return filename


def stage(args):
    out = args.project_dir.resolve()
    boot_decoder, boot_id = ("hevc", 2) if args.flat_hevc else ("prores", 1)
    route_receipt = args.flat_pcm or args.flat_avc_av1 or args.flat_wide_hevc
    route_output = None
    geometry = None
    if route_receipt:
        route_receipt = route_receipt.resolve(strict=True)
        route_rtl = standalone_sources(route_receipt, args.verified_source_snapshot)
    if args.flat_pcm:
        info = json.loads(route_receipt.read_text(encoding="utf-8"))
        route_input, route_output = info.get("input_codec", "prores"), info["output_codec"]
        if ((route_input, route_output) not in PCM_PERSONA_IDS or info["output_capacity"] != 0x4c0000 or
                info["capture_sha256"] != info["oracle_sha256"]):
            raise ValueError("expected a verified ProRes, AVC or HEVC input to PCM-output replay")
        boot_decoder, boot_id = f"{route_input}_pcm", PCM_PERSONA_IDS[route_input, route_output]
    if args.flat_avc_av1:
        if not any(path.name == "avc_av1_persona_lane.sv" for path in route_rtl):
            raise ValueError("expected the verified AVC to AV1 replay sources")
        boot_decoder, boot_id, route_output = "avc", 5, "av1"
    if args.flat_wide_hevc:
        geometry = json.loads(route_receipt.read_text(encoding="utf-8"))
        wide_id = {"1440p": 10, "uhd": 11}
        if (geometry["geometry"] not in wide_id or geometry["surface_read_window"] not in (1, 4) or
                geometry.get("encoder_input_bytes", 4) not in (4, 8) or
                geometry["capture_sha256"] != geometry["oracle_sha256"] or
                not any(path.name == "hevc_geometry_persona_lane.sv" for path in route_rtl)):
            raise ValueError("expected an exact joined HEVC to larger-raster AV1 replay")
        boot_decoder, boot_id, route_output = "hevc_geometry", wide_id[geometry["geometry"]], "av1"
    hevc_receipt = args.hevc or args.flat_hevc
    if boot_decoder == "prores":
        verified_prores = codec_sources(args.codec.resolve(strict=True))
    if hevc_receipt:
        verified_hevc, hevc_header = hevc_sources(hevc_receipt.resolve(strict=True))
    children = out / "prepared"
    out.mkdir(parents=True, exist_ok=False)
    if route_receipt:
        route_rtl, route_assets = stage_standalone_sources(out, route_receipt, route_output, route_rtl)
    probes = children / "starter"
    ddr = children / "emif"
    prepare_probes(SimpleNamespace(project_dir=probes, ddr=args.ddr, pcie=args.pcie, sfp=args.sfp,
                                   place=None, route=None, seed=args.seed))
    prepare_ddr(args.ddr, ddr, args.write_batch, args.read_chunk, args.read_window, args.interleave_reads)
    probe_lines, probe_files = qsf_files(probes, "hawkeye_static_probe")
    _, ddr_files = qsf_files(ddr, "hawkeye_codec_emif")
    files = {path: assignment for path, assignment in probe_files.items()
             if path.name not in {"hawkeye_static_probe.sv", "hawkeye_dual_memory.sv", "pr_probe.sv"}
             and not (path.is_relative_to(args.ddr.resolve()) and path.suffix == ".qip")}
    files.update(ddr_files)

    board = {}
    components = ""
    pcie_source = args.pcie / "hawkeye_pcie_native.sv"
    pcie_ports = top_ports(pcie_source.read_text(encoding="utf-8"), "hawkeye_pcie_native")
    board.update(pcie_ports)
    if args.host_mailbox:
        wrapper, app = prepare_mailbox_native(args.pcie, out)
        files = {path: assignment for path, assignment in files.items()
                 if path.name not in {"hawkeye_pcie_native.sv", "native_dma.sv"}}
        files.update({wrapper: "SYSTEMVERILOG_FILE", app: "SYSTEMVERILOG_FILE"})
        pcie_ports = top_ports(wrapper.read_text(encoding="utf-8"), "hawkeye_pcie_native_mailbox")
        components += instance("hawkeye_pcie_native_mailbox", "pcie", {name: name for name in pcie_ports})
    else:
        components += instance("hawkeye_pcie_native", "pcie", {name: name for name in pcie_ports})
    sfp_ports = top_ports((probes / "sfp_fabric_probe.sv").read_text(encoding="utf-8"), "sfp_fabric_probe")
    board.update(sfp_ports)
    components += instance("sfp_fabric_probe", "sfp", {name: name for name in sfp_ports})
    memory_ports = top_ports((ddr / "hawkeye_codec_emif.sv").read_text(encoding="utf-8"), "hawkeye_codec_emif")
    memory_wires, memory_instance = memory_binding(memory_ports, board, args.host_mailbox)

    host_ports = (HERE / "codec_fit_host_ports.svh").read_text(encoding="utf-8").rstrip()
    internal_signals = ""
    pr_qip = None
    if args.pr_ip:
        pr_qip = validate_ip(args.pr_ip, "hawkeye_pr_ip", PR_PORT_MAP)
        clock_qip = validate_ip(args.pr_clock_ip, "hawkeye_pr_iopll", PR_CLOCK_PORT_MAP)
        validate_pr_clock(args.pr_clock_ip)
        files[clock_qip] = "QIP_FILE"
        files[HERE / "hawkeye_pr_avmm_cdc.sv"] = "SYSTEMVERILOG_FILE"
        files[HERE / "hawkeye_transaction_cdc.sv"] = "SYSTEMVERILOG_FILE"
        internal_signals += """    logic [3:0] pr_pll_startup = '0;
    wire pr_clk, pr_clock_locked;
    wire ip_nreset, ip_read, ip_write, ip_waitrequest;
    wire [3:0] ip_address;
    wire [31:0] ip_writedata, ip_readdata;
    always_ff @(posedge clk_125m)
        if (!(&pr_pll_startup)) pr_pll_startup <= pr_pll_startup + 1'b1;
"""
        components += instance("hawkeye_pr_iopll", "pr_clock_pll", PR_CLOCK_PORT_MAP)
        ip_signals = {port: "pr_clk" if port == "clk" else signal.replace("pr_", "ip_", 1)
                      for port, signal in PR_PORT_MAP.items()}
        components += instance("hawkeye_pr_ip", "physical_pr_controller", ip_signals)
        bridge_ports = {"source_clk": "clk_125m", "pr_clk": "pr_clk", "reset_n": "fit_reset_n",
                        "clock_locked": "pr_clock_locked", "loader_nreset": "pr_nreset"}
        for signal in ("address", "read", "write", "writedata", "readdata", "waitrequest"):
            bridge_ports[f"source_{signal}"] = f"pr_{signal}"
            bridge_ports[f"ip_{signal}"] = f"ip_{signal}"
        bridge_ports["ip_nreset"] = "ip_nreset"
        components += instance("hawkeye_pr_avmm_cdc", "pr_avalon", bridge_ports)
    remaining = []
    for line in host_ports.splitlines():
        signal = line.strip().rstrip(",").rsplit(" ", 1)[1]
        pr_signal = signal in PR_PORT_MAP.values()
        if (pr_signal and args.pr_ip) or (not pr_signal and args.host_mailbox):
            internal_signals += "    " + line.strip().split(" ", 1)[1].rstrip(",") + ";\n"
        else:
            remaining.append(line.rstrip(","))
    host_ports = ",\n".join(remaining)
    physical_ports = ",\n".join(f"    {declaration} {name}" for name, declaration in board.items())
    all_ports = physical_ports + (",\n" + host_ports if host_ports else "")
    header = f"module {PROJECT} (\n{all_ports}\n);\n"
    source = header + internal_signals + f'''    import hawkeye_frame_pkg::*;
    localparam logic [1:0] ACTIVE_STREAMS = 2'd{(1 << args.streams) - 1};
    localparam logic [255:0] BASE_ID = 256'h{args.build_id};
    wire [1:0] command_valid = fit_command_valid & ACTIVE_STREAMS;
    wire [1:0] command_ready;
    assign fit_command_ready = command_ready & ACTIVE_STREAMS;
    wire persona_quiesce;
    wire [1:0] persona_idle;
    wire [1:0][$bits(frame_command_t)-1:0] persona_command;
    wire [1:0] persona_command_valid, persona_command_ready, force_keyframe;
    wire [1:0][$bits(persona_result_t)-1:0] persona_result;
    wire [1:0] persona_result_valid;
    wire [1:0] persona_release_valid;
    wire [1:0][$bits(frame_tag_t)-1:0] persona_release_tag;
    wire a_isolated, b_isolated;
    wire identity_valid;
    wire [31:0] identity_persona_id;

    wire [1:0] fence_valid = persona_result_valid;
    wire [1:0][$bits(frame_tag_t)-1:0] fence_tag;
    for (genvar stream = 0; stream < 2; stream++) begin : output_fences
        persona_result_t result;
        assign result = persona_result[stream];
        assign fence_tag[stream] = result.tag;
    end
''' + memory_wires
    source += '''    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \\"FORCED IF ASYNCHRONOUS\\"" *)
    logic [1:0] ready_meta = 0, ready_sync = 0;
    always_ff @(posedge clk_125m) begin
        ready_meta <= {b_idle, a_idle};
        ready_sync <= ready_meta;
    end
    wire memory_idle = &(ready_sync | ~ACTIVE_STREAMS);
    hawkeye_memory_isolation a_isolate (.memory_clk(a_memory_clk), .isolate(isolated), .isolated(a_isolated));
    hawkeye_memory_isolation b_isolate (.memory_clk(b_memory_clk), .isolate(isolated), .isolated(b_isolated));
'''
    identity_parameter = f", .BOOT_PERSONA_ID(32'd{boot_id})" if boot_id != 1 else ""
    output_parameter = ", .OUTPUT_BYTES(64'h004c_0000)" if args.flat_pcm else ""
    source += (f"    hawkeye_static_control #(.BASE_ID(BASE_ID){identity_parameter}{output_parameter}) control "
               "(.clk(clk_125m), .reset_n(fit_reset_n), .*);\n")
    if args.host_mailbox:
        source += (HERE / "codec_fit_mailbox.svh").read_text(encoding="utf-8")
    if args.jtag_mailbox:
        jtag_include = out / "codec_fit_jtag_mailbox.svh"
        jtag_include.write_bytes((HERE / jtag_include.name).read_bytes())
    source += components + memory_instance
    source += instance(f"hawkeye_{boot_decoder}_persona", "codec_region", {name: name for name in persona_ports()})
    (out / f"{PROJECT}.sv").write_text(source + "endmodule\n", encoding="utf-8")

    for name in ("hawkeye_memory_isolation.sv", "arria10_pr_loader.sv", "hawkeye_static_control.sv"):
        files[HERE / name] = "SYSTEMVERILOG_FILE"
    if args.host_mailbox:
        for name in ("hawkeye_transaction_cdc.sv", "hawkeye_pcie_mailbox.sv", "hawkeye_control_mailbox.sv",
                     "hawkeye_host_memory_cdc.sv", "hawkeye_host_emif_port.sv"):
            files[HERE / name] = "SYSTEMVERILOG_FILE"
        if args.jtag_mailbox:
            files[HERE / "hawkeye_jtag_mailbox.sv"] = "SYSTEMVERILOG_FILE"
    for name in ("codec_lane_control.sv", "frame_gate.sv", "persona_switch.sv"):
        files[HERE.parent / name] = "SYSTEMVERILOG_FILE"

    boot_persona = write_persona(out, boot_decoder, boot_id, args.streams, geometry)
    if route_receipt:
        boot_sources = [*route_rtl, boot_persona]
    else:
        boot_rtl = verified_hevc if args.flat_hevc else verified_prores
        boot_sources = [*boot_rtl, HERE.parent / f"{boot_decoder}_av1_persona_lane.sv", boot_persona]
    sources_by_revision = {(PROJECT, boot_decoder): boot_sources}
    if args.hevc:
        hevc = write_persona(out, "hevc", 2, args.streams)
        sources_by_revision[("prores_av1_impl", "prores")] = boot_sources
        sources_by_revision[("hevc_av1_impl", "hevc")] = [*verified_hevc, HERE.parent / "hevc_av1_persona_lane.sv", hevc]

    sdc = (HERE / "static_probe.sdc").read_text(encoding="utf-8")
    sdc = "\n".join(line for line in sdc.splitlines() if "observed[*]" not in line) + "\n"
    if args.host_mailbox or args.pr_ip:
        sdc += (HERE / "mailbox_cdc.sdc").read_text(encoding="utf-8")
    if args.host_mailbox:
        sdc += "hawkeye_mailbox_cdc *bar0_mailbox*request_bridge*\n"
        for bank in range(args.streams):
            sdc += f"hawkeye_mailbox_cdc {{*host_memory*banks[{bank}]*relay*}}\n"
    if args.pr_ip:
        sdc += "hawkeye_mailbox_cdc {*pr_avalon*clock_crossing*|}\n"
    if args.jtag_mailbox:
        sdc = sdc.replace("set jtag_clock [get_clocks altera_reserved_tck]",
                          "set jtag_clock [get_clocks -include_generated_clocks altera_reserved_tck]")
        sdc += "hawkeye_mailbox_cdc {*jtag_mailbox*scan*request_bridge*|}\n"
    (out / "codec_fit.sdc").write_text(sdc, encoding="utf-8")
    assignments = [line for line in probe_lines if "-name VIRTUAL_PIN " not in line and (
        line.startswith(("set_location_assignment", "set_instance_assignment")) or
        re.match(r"set_global_assignment -name (FAMILY|DEVICE|PROJECT_OUTPUT_DIRECTORY|NUM_PARALLEL_PROCESSORS|"
                 r"OPTIMIZE_HOLD_TIMING|RESERVE_ALL_UNUSED_PINS_WEAK_PULLUP|SEED|VERILOG_MACRO) ", line))]
    assignments += [f"set_global_assignment -name TOP_LEVEL_ENTITY {PROJECT}"]
    if args.jtag_mailbox:
        assignments += ['set_global_assignment -name SEARCH_PATH "."',
                        'set_global_assignment -name VERILOG_MACRO "HAWKEYE_JTAG_MAILBOX=1"']
    if args.codec_cdc_sdc:
        for gray_stage in ("rgray_w1", "rgray_w2", "rgray_w3", "wgray_r1", "wgray_r2", "wgray_r3"):
            assignments.append('set_instance_assignment -name SYNCHRONIZER_IDENTIFICATION "FORCED IF ASYNCHRONOUS" '
                               f'-to {{*codec_region*|{gray_stage}[*]}}')
    files = {HERE.parent / "hawkeye_frame_pkg.sv": "SYSTEMVERILOG_FILE",
             out / f"{PROJECT}.sv": "SYSTEMVERILOG_FILE", **files}
    if args.host_mailbox:
        files = {HERE / "hawkeye_mem_pkg.sv": "SYSTEMVERILOG_FILE", **files}
    for path, assignment in files.items():
        assignments.append(f'set_global_assignment -name {assignment} "{os.path.relpath(path, out)}"')
    for port in host_ports.splitlines():
        target = port.strip().rstrip(",").rsplit(" ", 1)[1]
        if "[" in port:
            target = f"{{{target}[*]}}"
        assignments.append(f"set_instance_assignment -name VIRTUAL_PIN ON -to {target}")
    revisions = []
    if args.hevc:
        assignments += [
            f"set_instance_assignment -name PARTITION codec_partition -to codec_region -entity {PROJECT}",
            f"set_instance_assignment -name PARTIAL_RECONFIGURATION_PARTITION ON -to codec_region -entity {PROJECT}",
            f'set_instance_assignment -name PLACE_REGION "{format_rectangle(args.place)}" -to codec_region',
            'set_instance_assignment -name RESERVE_PLACE_REGION ON -to codec_region',
            'set_instance_assignment -name CORE_ONLY_PLACE_REGION ON -to codec_region',
            f'set_instance_assignment -name ROUTE_REGION "{format_rectangle(args.route)}" -to codec_region',
            'set_instance_assignment -name RESERVE_ROUTE_REGION OFF -to codec_region',
            'set_global_assignment -name GENERATE_PR_RBF_FILE ON',
            'set_global_assignment -name ON_CHIP_BITSTREAM_DECOMPRESSION OFF',
        ]
    recorded = dict(files)
    if args.jtag_mailbox:
        recorded[jtag_include] = "INCLUDE"
    codec_cdc_sdc = args.codec_cdc_sdc.resolve(strict=True) if args.codec_cdc_sdc else None
    if codec_cdc_sdc:
        recorded[codec_cdc_sdc] = "SDC_FILE"
    if pr_qip:
        recorded[pr_qip] = "QIP_FILE"
    if hevc_receipt:
        recorded[hevc_header] = "INCLUDE"
    if route_receipt:
        for asset in route_assets:
            recorded[asset] = "ROM" if asset.suffix == ".hex" else "INCLUDE"
    for (revision, decoder), sources in sources_by_revision.items():
        revisions.append(revision)
        revision_assignments = list(assignments)
        for path in sources:
            kind = "SYSTEMVERILOG_FILE" if path.suffix == ".sv" else "VERILOG_FILE"
            revision_assignments.append(f'set_global_assignment -name {kind} "{os.path.relpath(path, out)}"')
            recorded[path] = kind
        if decoder == "hevc":
            revision_assignments.append(
                f'set_global_assignment -name SEARCH_PATH "{os.path.relpath(hevc_header.parent, out)}"')
        if route_receipt and route_assets:
            revision_assignments.append(
                f'set_global_assignment -name SEARCH_PATH "{os.path.relpath(route_assets[0].parent, out)}"')
        if args.hevc:
            if revision == PROJECT:
                revision_assignments.append("set_global_assignment -name REVISION_TYPE PR_BASE")
                revision_assignments.append(
                    f"set_instance_assignment -name EXPORT_PARTITION_SNAPSHOT_FINAL pr_static.qdb -to | -entity {PROJECT}")
            else:
                revision_assignments.append("set_global_assignment -name REVISION_TYPE PR_IMPL")
                revision_assignments.append(
                    f"set_instance_assignment -name QDB_FILE_PARTITION pr_static.qdb -to | -entity {PROJECT}")
                revision_assignments.append(
                    f"set_instance_assignment -name ENTITY_REBINDING hawkeye_{decoder}_persona -to codec_region -entity {PROJECT}")
        revision_assignments.append("set_global_assignment -name SDC_FILE codec_fit.sdc")
        if pr_qip:
            # The PR IP SDC discovers the user clock defined by the earlier PLL and SDC.
            revision_assignments.append(f'set_global_assignment -name QIP_FILE "{os.path.relpath(pr_qip, out)}"')
        if codec_cdc_sdc:
            revision_assignments.append(f'set_global_assignment -name SDC_FILE "{os.path.relpath(codec_cdc_sdc, out)}"')
        (out / f"{revision}.qsf").write_text("\n".join(revision_assignments) + "\n", encoding="utf-8")
    (out / f"{PROJECT}.qpf").write_text(
        "".join(f'PROJECT_REVISION = "{revision}"\n' for revision in revisions), encoding="utf-8")
    project_files = [f"{PROJECT}.qpf", "codec_fit.sdc", *[f"{revision}.qsf" for revision in revisions]]
    receipt = {
        "stream_count": args.streams,
        "boot_persona_id": boot_id,
        "output_codec": route_output or "av1",
        "output_geometry": geometry["geometry"] if geometry else "1080p",
        "route_replay_receipt_sha256": digest(route_receipt) if route_receipt else None,
        "expected_base_id": args.build_id,
        "scope": ("Physical interfaces with native PCIe BAR mailbox" if args.host_mailbox else
                  "Physical interfaces with virtual host descriptor and DMA status ports"),
        "physical_pr_controller": bool(args.pr_ip),
        "jtag_mailbox": args.jtag_mailbox,
        "pr_clock_mhz": 62.5 if args.pr_ip else None,
        "native_write_batch": args.write_batch,
        "native_256bit_read_chunk": args.read_chunk,
        "native_read_window": args.read_window,
        "native_interleaved_reads": args.interleave_reads,
        "revisions": revisions,
        "sources": {os.path.relpath(path, out): digest(path) for path in recorded},
        "project_files": {name: digest(out / name) for name in project_files},
    }
    (out / "preparation.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(out / f"{PROJECT}.qpf")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_dir", type=Path)
    parser.add_argument("--pcie", type=Path, required=True)
    parser.add_argument("--ddr", type=Path, required=True)
    parser.add_argument("--sfp", type=Path, required=True)
    parser.add_argument("--codec", type=Path, help="verified ProRes codec build directory")
    persona_mode = parser.add_mutually_exclusive_group()
    persona_mode.add_argument("--hevc", type=Path, help="verified HEVC lane result.json receipt for a second PR persona")
    persona_mode.add_argument("--flat-hevc", type=Path, help="verified HEVC lane receipt for a standalone diagnostic")
    persona_mode.add_argument("--flat-pcm", type=Path, help="verified PCM-output result.json for a standalone diagnostic")
    persona_mode.add_argument("--flat-avc-av1", type=Path, help="verified AVC-to-AV1 result.json for a standalone diagnostic")
    persona_mode.add_argument("--flat-wide-hevc", type=Path, help="verified HEVC-to-1440p/UHD AV1 standalone replay receipt")
    parser.add_argument("--verified-source-snapshot", type=Path,
                        help="alternate source directory for files that match the original replay hashes")
    parser.add_argument("--pr-ip", type=Path, help="output directory from the exact-device generate_pr_ip.sh run")
    parser.add_argument("--pr-clock-ip", type=Path, help="output directory containing the generated 62.5 MHz hawkeye_pr_iopll")
    parser.add_argument("--host-mailbox", action="store_true", help="use native PCIe PIO for control and replay bytes")
    parser.add_argument("--jtag-mailbox", action="store_true", help="also route Virtual JTAG to the host mailbox")
    parser.add_argument("--codec-cdc-sdc", type=Path, help="additional persona CDC constraints")
    parser.add_argument("--write-batch", type=int, choices=(1, 2, 4, 8), default=1)
    parser.add_argument("--read-chunk", type=int, choices=(1, 2, 4, 8), default=1)
    parser.add_argument("--read-window", type=int, choices=(1, 2, 4, 8, 16), default=1)
    parser.add_argument("--interleave-reads", action="store_true")
    parser.add_argument("--place", type=rectangle)
    parser.add_argument("--route", type=rectangle)
    parser.add_argument("--seed", type=int, default=3)
    parser.add_argument("--streams", type=int, choices=(1, 2), default=1)
    parser.add_argument("--build-id", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{64}", args.build_id) or args.seed < 1:
        parser.error("a 64-digit lowercase hexadecimal build ID and a positive seed are required")
    if args.read_window > 1 and (args.write_batch == 1 or args.read_chunk > 1):
        parser.error("--read-window requires --write-batch greater than 1 and --read-chunk 1")
    if args.interleave_reads and args.read_window == 1:
        parser.error("--interleave-reads requires a read window greater than 1")
    if bool(args.pr_ip) != bool(args.pr_clock_ip):
        parser.error("provide --pr-ip and --pr-clock-ip together for the physical PR controller")
    if args.jtag_mailbox and not args.host_mailbox:
        parser.error("--jtag-mailbox requires --host-mailbox")
    standalone = args.flat_hevc or args.flat_pcm or args.flat_avc_av1 or args.flat_wide_hevc
    if not args.codec and not standalone:
        parser.error("provide --codec for the ProRes build sources")
    if standalone and (args.codec or args.pr_ip or args.streams != 1):
        parser.error("standalone diagnostics use one stream and their own codec receipt without PR")
    if bool(args.hevc) != bool(args.place) or bool(args.hevc) != bool(args.route):
        parser.error("provide --hevc with both --place and --route to stage PR revisions")
    if args.place:
        x1, y1, x2, y2 = args.place
        rx1, ry1, rx2, ry2 = args.route
        if not (rx1 <= x1 and ry1 <= y1 and x2 <= rx2 and y2 <= ry2):
            parser.error("the routing region must contain the placement region")
    stage(args)


if __name__ == "__main__":
    main()
