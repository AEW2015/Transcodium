#!/usr/bin/env python3
"""Export tested 5B23 DDR4-1600 pins and native EMIF as two codec AXI ports."""

import argparse
import os
from pathlib import Path
import re
import shutil
import xml.etree.ElementTree as ET

from prepare_static_probe import merge_pins, remove_ddr_clock_bridge, top_ports


HERE = Path(__file__).resolve().parent
PROJECT = "hawkeye_codec_emif"

# Per-bank signals shared with the codec lane; size 32 bytes per beat.
AXI_PORTS = {
    "awvalid": "input wire", "awready": "output wire", "awaddr": "input wire [63:0]", "awid": "input wire [6:0]",
    "wvalid": "input wire", "wready": "output wire", "wdata": "input wire [255:0]", "wstrb": "input wire [31:0]",
    "bvalid": "output wire", "bready": "input wire", "bresp": "output wire [1:0]", "bid": "output wire [6:0]",
    "arvalid": "input wire", "arready": "output wire", "araddr": "input wire [63:0]", "arlen": "input wire [7:0]",
    "arid": "input wire [6:0]", "rvalid": "output wire", "rready": "input wire", "rlast": "output wire",
    "rresp": "output wire [1:0]", "rid": "output wire [6:0]", "rdata": "output wire [255:0]",
}


def instance(module, name, connections, params=""):
    joined = ",\n".join(f"        .{port}({wire})" for port, wire in connections.items())
    return f"    {module}{params} {name} (\n{joined}\n    );\n"


def verify_ordered_port(directory, module, required_reads):
    metadata = ET.parse(directory.with_suffix(".ip"))
    parameters = {}
    for parameter in metadata.iterfind(".//{*}parameter"):
        name = parameter.get("parameterId")
        if name in {"maximumPendingReadTransactions", "minimumResponseLatency"}:
            parameters[name] = int(parameter.findtext("{*}value"))
    if (parameters.get("maximumPendingReadTransactions", 0) < required_reads or
            parameters.get("minimumResponseLatency", 0) < 1):
        raise ValueError(f"{module} native port needs {required_reads} pending reads and positive response latency")
    wrappers = list(directory.glob(f"altera_emif_[0-9]*/synth/{module}_altera_emif_*.v"))
    if len(wrappers) != 1 or not re.search(r'\.PRI_HMC_CFG_REORDER_RDATA\s*\(\s*"enable"\s*\)',
                                           wrappers[0].read_text(encoding="utf-8")):
        raise ValueError(f"{module} does not expose the verified ordered native read-data configuration")


def binding(bank, module, expected_data, expected_addr, base, physical, generated, write_batch, read_chunk, read_window,
            interleave_reads):
    expected = {
        "amm_writedata_0": f"input wire [{expected_data - 1}:0]",
        "amm_readdata_0": f"output wire [{expected_data - 1}:0]",
        "amm_address_0": f"input wire [{expected_addr - 1}:0]",
        "amm_byteenable_0": f"input wire [{expected_data // 8 - 1}:0]",
        "amm_burstcount_0": "input wire [6:0]",
        "amm_ready_0": "output wire",
        "amm_readdatavalid_0": "output wire",
        "amm_read_0": "input wire",
        "amm_write_0": "input wire",
    }
    for name, declaration in expected.items():
        if generated.get(name) != declaration:
            raise ValueError(f"unexpected {module} native EMIF port {name}")
    ports = {f"{bank}_{name}": decl for name, decl in AXI_PORTS.items()}
    ports.update({f"{bank}_{name}": "output wire" for name in
                  ("memory_clk", "memory_reset_n", "memory_ready", "cal_failed", "idle")})

    emif = {
        "global_reset_n": f"{bank}_reference_ready && memory_run",
        "pll_ref_clk": f"{bank}_memory_ref_clock",
        "oct_rzqin": f"{bank}_bank_b_emif_oct_oct_rzqin",
        "local_cal_success": f"{bank}_cal_success",
        "local_cal_fail": f"{bank}_cal_failed",
        "emif_usr_reset_n": f"{bank}_memory_reset_n",
        "emif_usr_clk": f"{bank}_memory_clk",
    }
    for name, decl in generated.items():
        if name.startswith("mem_"):
            wire = f"{bank}_bank_b_emif_mem_{name}"
            if physical.get(wire) != decl:
                raise ValueError(f"unexpected {bank} physical pin port {wire}: {physical.get(wire)} != {decl}")
            emif[name] = wire
    declarations = f'''    wire {bank}_reference_ready, {bank}_cal_success;
    assign {bank}_memory_ready = {bank}_memory_reset_n && {bank}_cal_success && !{bank}_cal_failed;
'''
    bridge = {"clk": f"{bank}_memory_clk", "reset_n": f"{bank}_memory_reset_n",
              "calibrated": f"{bank}_memory_ready", "idle": f"{bank}_idle"}
    bridge.update({name: f"{bank}_{name}" for name in AXI_PORTS})
    for name, decl in expected.items():
        local = name.removesuffix("_0")
        wire = f"{bank}_{local}"
        local_type = decl.split(" ", 1)[1]
        declarations += f"    {local_type} {wire};\n"
        emif[name] = wire
        bridge[local] = wire
    if emif.keys() != generated.keys():
        raise ValueError(f"unbound {module} ports: {generated.keys() - emif.keys()}")

    source = declarations + instance("hawkeye_ddr_ref_ready", f"{bank}_clock_check", {
        "clk_125m": "clk_125m", "reference_clk": f"{bank}_memory_ref_clock",
        "source_locked": "a_pll_locked" if bank == "a" else "1'b1",
        "reference_ready": f"{bank}_reference_ready",
    })
    source += instance(module, f"bank_{bank}_emif", emif)
    entity = "hawkeye_emif_batch" if write_batch > 1 else "hawkeye_emif_bridge"
    batch_parameters = ""
    if write_batch > 1:
        batch_parameters = f", .DEPTH({write_batch}), .READ_WINDOW({read_window})"
        if interleave_reads:
            batch_parameters += ", .INTERLEAVE_READS(1'b1)"
    params = (f" #(.MEM_WIDTH({expected_data}), .MEM_ADDR_WIDTH({expected_addr}), "
              f".BANK_BASE(64'h{base:016x}), .RANGE_SIZE(64'h0300_0000), .READ_CHUNK({read_chunk}){batch_parameters})")
    source += instance(entity, f"{bank}_bridge", bridge, params)
    return ports, source


def prepare(ddr, out, write_batch=1, read_chunk=1, read_window=1, interleave_reads=False):
    if read_window > 1 and (write_batch == 1 or read_chunk > 1):
        raise ValueError("the read window requires a write batch and single-word native read commands")
    if interleave_reads and read_window == 1:
        raise ValueError("interleaving requires an active ordered read window")
    ddr = ddr.resolve(strict=True)
    out = out.resolve()
    source = (ddr / "hawkeye_dual_memory.sv").read_text(encoding="utf-8")
    physical = top_ports(remove_ddr_clock_bridge(source), "hawkeye_dual_memory")
    pins, package_pins = merge_pins((ddr / "hawkeye_assignments.tcl").read_text().splitlines(), physical)
    ports = dict(physical)
    ports["memory_run"] = "input wire"
    rtl = '''    logic [16:0] pll_startup = '0;
    wire a_pll_locked;
    always_ff @(posedge clk_125m)
        if (!(&pll_startup)) pll_startup <= pll_startup + 1'b1;
    memory_ref_iopll pll (
        .refclk(clk_125m), .rst(!(&pll_startup)), .outclk_0(a_clock_feedback), .locked(a_pll_locked)
    );
'''
    qips = [(ddr / "memory_ref_iopll" / "memory_ref_iopll.qip").resolve(strict=True)]
    for bank, design, width, address_bits, base in (("a", "ed_bank_a", 256, 25, 0),
                                                   ("b", "ed_synth", 512, 26, 0x40000000)):
        module = f"{design}_bank_b_emif"
        directory = ddr / "ip" / design / module
        if write_batch > 1:
            required_reads = write_batch + read_window if interleave_reads else max(write_batch, read_window)
            verify_ordered_port(directory, module, required_reads)
        exported = (directory / "synth" / f"{module}.v").read_text(encoding="utf-8")
        port_bindings, bank_rtl = binding(bank, module, width, address_bits, base,
                                         physical, top_ports(exported, module), write_batch, read_chunk, read_window,
                                         interleave_reads)
        ports.update(port_bindings)
        rtl += "\n" + bank_rtl
        qips.append((directory / f"{module}.qip").resolve(strict=True))

    out.mkdir(parents=True, exist_ok=False)
    port_list = ",\n".join(f"    {declaration} {name}" for name, declaration in ports.items())
    source = f"module {PROJECT} (\n{port_list}\n);\n{rtl}endmodule\n"
    (out / f"{PROJECT}.sv").write_text(source, encoding="utf-8")
    for filename in ("hawkeye_ddr_ref_ready.sv", "hawkeye_emif_bridge.sv", "codec_emif.sdc"):
        shutil.copyfile(HERE / filename, out / filename)
    assigns = f'''set_global_assignment -name FAMILY "Arria 10"
set_global_assignment -name DEVICE 10AX048E4F29E3SG
set_global_assignment -name TOP_LEVEL_ENTITY {PROJECT}
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name SYSTEMVERILOG_FILE {PROJECT}.sv
set_global_assignment -name SYSTEMVERILOG_FILE hawkeye_ddr_ref_ready.sv
set_global_assignment -name SYSTEMVERILOG_FILE hawkeye_emif_bridge.sv
'''
    if write_batch > 1:
        shutil.copyfile(HERE / "hawkeye_emif_batch.sv", out / "hawkeye_emif_batch.sv")
        assigns += "set_global_assignment -name SYSTEMVERILOG_FILE hawkeye_emif_batch.sv\n"
    if read_window > 1:
        filename = "hawkeye_emif_read_window.sv"
        shutil.copyfile(HERE / filename, out / filename)
        assigns += f"set_global_assignment -name SYSTEMVERILOG_FILE {filename}\n"
    if interleave_reads:
        filename = "hawkeye_emif_command_mux.sv"
        shutil.copyfile(HERE / filename, out / filename)
        assigns += f"set_global_assignment -name SYSTEMVERILOG_FILE {filename}\n"
    for qip in qips:
        assigns += f'set_global_assignment -name QIP_FILE "{os.path.relpath(qip, out)}"\n'
    for name, declaration in ports.items():
        if name not in physical:
            target = f"{{{name}[*]}}" if "[" in declaration else name
            assigns += f"set_instance_assignment -name VIRTUAL_PIN ON -to {target}\n"
    assigns += "\n".join(pins) + "\nset_global_assignment -name SDC_FILE codec_emif.sdc\n"
    (out / f"{PROJECT}.qsf").write_text(assigns, encoding="utf-8")
    (out / f"{PROJECT}.qpf").write_text(f'PROJECT_REVISION = "{PROJECT}"\n', encoding="utf-8")
    print(f"Prepared codec memory project with {len(package_pins)} explicit package pins: {out / f'{PROJECT}.qpf'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ddr_project", type=Path, help="starter's generated dual DDR4-1600 project")
    parser.add_argument("new_project", type=Path)
    parser.add_argument("--write-batch", type=int, choices=(1, 2, 4, 8), default=1)
    parser.add_argument("--read-chunk", type=int, choices=(1, 2, 4, 8), default=1)
    parser.add_argument("--read-window", type=int, choices=(1, 2, 4, 8, 16), default=1)
    parser.add_argument("--interleave-reads", action="store_true")
    args = parser.parse_args()
    if args.read_window > 1 and (args.write_batch == 1 or args.read_chunk > 1):
        parser.error("--read-window requires --write-batch greater than 1 and --read-chunk 1")
    if args.interleave_reads and args.read_window == 1:
        parser.error("--interleave-reads requires a read window greater than 1")
    prepare(args.ddr_project, args.new_project, args.write_batch, args.read_chunk, args.read_window,
            args.interleave_reads)


if __name__ == "__main__":
    main()
