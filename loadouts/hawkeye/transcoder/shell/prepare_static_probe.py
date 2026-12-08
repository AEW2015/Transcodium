#!/usr/bin/env python3
"""Compose the three generated 5B23 starter designs into a co-residency probe."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil

from prepare_pr_probe import format_rectangle, rectangle
from pr_manifest import digest


PROJECT = "hawkeye_static_probe"
SOURCE = Path(__file__).resolve().parent
STARTER = SOURCE.parents[1]


def top_ports(source, name):
    match = re.search(rf"\bmodule\s+{name}\s*\((.*?)\);", source, re.S)
    if not match:
        raise ValueError(f"cannot find the port list of {name}")
    header = match[1].split("`elsif", 1)[0].replace("`ifdef HAWKEYE_GCK0_156", "")
    header = re.sub(r"//[^\n]*", "", header)
    ports = {}
    declaration = None
    for raw in header.split(","):
        token = raw.strip()
        parts = re.fullmatch(r"((?:input|output|inout)\s+wire(?:\s+\[\d+:\d+\])?)\s+(\w+)", token)
        if parts:
            declaration, token = parts.groups()
            declaration = " ".join(declaration.split())
        if not declaration or not re.fullmatch(r"\w+", token) or token in ports:
            raise ValueError(f"unsupported port declaration in {name}: {raw}")
        ports[token] = declaration
    return ports


def project_assignments(qsf, artifact_root, input_files, macros, pin_settings):
    for line in qsf.read_text(encoding="utf-8").splitlines():
        if re.match(r"set_(?:location|instance)_assignment\s", line):
            pin_settings.append(line)
        elif re.match(r"set_global_assignment -name (?:QIP_FILE|SYSTEMVERILOG_FILE|VERILOG_MACRO) ", line):
            _, option, assignment, value = shlex.split(line)
            if option != "-name":
                raise ValueError(f"unexpected assignment: {line}")
            if assignment == "VERILOG_MACRO":
                macros.add(value)
            else:
                path = (artifact_root / value).resolve(strict=True)
                if path.name not in {"clockchip_probe.sv", "i2c_read_byte.sv", "hawkeye_dual_memory.sv",
                                     "sfp_fabric_probe.sv"}:
                    input_files[path] = assignment


def remove_ddr_clock_bridge(source):
    source, count = re.subn(r"(?m)^    inout wire (?:b_)?clock_s(?:cl|da),\n", "", source)
    if count != 4:
        raise ValueError("expected four Bank B I2C port declarations")
    source, count = re.subn(r"(?m)^        \.clock_s(?:cl|da)\(b_clock_s(?:cl|da)\),\n", "", source)
    if count != 2:
        raise ValueError("expected two Bank B I2C port connections")
    source, count = re.subn(
        r"    clockchip_probe\s+#\([^\n]+\) clock_setup \(\n[^\n]+\n    \);\n", "", source,
    )
    if count != 1 or "clock_scl" in source or "clock_sda" in source:
        raise ValueError("expected a single removable Bank B I2C bridge")
    return source


def merge_pins(pin_settings, ports):
    pins = {}
    targets = {}
    assignments = {}
    for line in pin_settings:
        target = line.split(" -to ", 1)[-1].strip().strip('"{}')
        if target in {"b_clock_scl", "b_clock_sda"}:
            continue
        if target.split("[", 1)[0] not in ports:
            raise ValueError(f"pin assignment refers to an unknown port: {line}")
        tokens = shlex.split(line)
        if tokens[0] == "set_location_assignment":
            pin = tokens[1]
            if pins.setdefault(pin, target) != target or targets.setdefault(target, pin) != pin:
                raise ValueError(f"conflicting location: {line}")
            key, value = ("location", target), pin
        else:
            key, value = (tokens[2], target), tuple(tokens[3:tokens.index("-to")])
        if key in assignments:
            if assignments[key][0] != value:
                raise ValueError(f"conflicting instance assignment: {line}")
            continue
        assignments[key] = (value, line)
    return [line for value, line in assignments.values()], pins


def compose(args):
    out = args.project_dir.resolve()
    ddr = args.ddr.resolve(strict=True)
    pcie = args.pcie.resolve(strict=True)
    sfp = args.sfp.resolve(strict=True)
    ddr_source = remove_ddr_clock_bridge((ddr / "hawkeye_dual_memory.sv").read_text(encoding="utf-8"))
    sfp_original = (sfp / "sfp_fabric_probe.sv").read_text(encoding="utf-8")
    sfp_source, count = re.subn(r"\.sld_instance_index\(0\)", ".sld_instance_index(4)", sfp_original)
    if count != 1:
        raise ValueError("expected one SFP virtual JTAG instance to relocate from index 0")
    wrappers = [
        ("pcie", "hawkeye_pcie_native", (pcie / "hawkeye_pcie_native.sv").read_text(encoding="utf-8")),
        ("ddr", "hawkeye_dual_memory", ddr_source),
        ("sfp", "sfp_fabric_probe", sfp_source),
    ]
    ports = {}
    instances = []
    for instance, entity, source in wrappers:
        connections = []
        for name, declaration in top_ports(source, entity).items():
            if name in ports and (name != "clk_125m" or ports[name] != declaration):
                raise ValueError(f"unexpected shared port: {name}")
            ports[name] = declaration
            connections.append(f"        .{name}({name})")
        instances.append(f"    {entity} {instance} (\n" + ",\n".join(connections) + "\n    );")
    ports["observed"] = "output wire [15:0]"
    instances.append("    hawkeye_pr_probe probe (.clk_125m(clk_125m), .observed(observed));")
    port_list = ",\n".join(f"    {declaration} {name}" for name, declaration in ports.items())
    top = f"module {PROJECT} (\n{port_list}\n);\n" + "\n".join(instances) + "\nendmodule\n"

    artifacts = {}
    macros = set()
    settings = []
    for root, name in ((pcie, "hawkeye_pcie_native"), (ddr, "ed_synth"), (sfp, "sfp_gck0_156")):
        project_assignments(root / f"{name}.qsf", root, artifacts, macros, settings)
    if not {"HAWKEYE_DMA_SG=1", "HAWKEYE_GCK0_156=1"}.issubset(macros):
        raise ValueError("expected the native scatter and sfp_gck0_156 revisions")
    settings.extend((ddr / "hawkeye_assignments.tcl").read_text(encoding="utf-8").splitlines())
    settings.extend((sfp / "sfp_pins.tcl").read_text(encoding="utf-8").splitlines())
    settings = [line for line in settings if line.strip() and not line.lstrip().startswith("#")]
    merged, pins = merge_pins(settings, ports)
    artifacts.update({STARTER / "clockchip_probe" / name: "SYSTEMVERILOG_FILE"
                      for name in ("clockchip_probe.sv", "i2c_read_byte.sv")})

    placement = ""
    base = ""
    implementation = ""
    revisions = (PROJECT,)
    if args.place:
        placement = f'''set_instance_assignment -name PARTITION probe_slot -to probe|slot -entity {PROJECT}
set_instance_assignment -name PARTIAL_RECONFIGURATION_PARTITION ON -to probe|slot -entity {PROJECT}
set_instance_assignment -name PLACE_REGION "{format_rectangle(args.place)}" -to probe|slot
set_instance_assignment -name RESERVE_PLACE_REGION ON -to probe|slot
set_instance_assignment -name CORE_ONLY_PLACE_REGION ON -to probe|slot
set_instance_assignment -name ROUTE_REGION "{format_rectangle(args.route)}" -to probe|slot
set_instance_assignment -name RESERVE_ROUTE_REGION OFF -to probe|slot
set_global_assignment -name GENERATE_PR_RBF_FILE ON
set_global_assignment -name ON_CHIP_BITSTREAM_DECOMPRESSION OFF
'''
        base = f'''set_global_assignment -name REVISION_TYPE PR_BASE
set_instance_assignment -name EXPORT_PARTITION_SNAPSHOT_FINAL pr_static.qdb -to | -entity {PROJECT}
'''
        implementation = f'''set_global_assignment -name REVISION_TYPE PR_IMPL
set_instance_assignment -name QDB_FILE_PARTITION pr_static.qdb -to | -entity {PROJECT}
'''
        revisions += ("static_probe_a", "static_probe_b")

    out.mkdir(parents=True, exist_ok=False)
    (out / f"{PROJECT}.sv").write_text(top, encoding="utf-8")
    (out / "hawkeye_dual_memory.sv").write_text(ddr_source, encoding="utf-8")
    (out / "sfp_fabric_probe.sv").write_text(sfp_source, encoding="utf-8")
    for filename in ("pr_probe.sv", "static_probe.sdc"):
        shutil.copyfile(SOURCE / filename, out / filename)
    common = f'''set_global_assignment -name FAMILY "Arria 10"
set_global_assignment -name DEVICE 10AX048E4F29E3SG
set_global_assignment -name TOP_LEVEL_ENTITY {PROJECT}
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 4
set_global_assignment -name OPTIMIZE_HOLD_TIMING "ALL PATHS"
set_global_assignment -name RESERVE_ALL_UNUSED_PINS_WEAK_PULLUP "AS INPUT TRI-STATED"
set_global_assignment -name SEED {args.seed}
'''
    for path in (f"{PROJECT}.sv", "hawkeye_dual_memory.sv", "sfp_fabric_probe.sv", "pr_probe.sv"):
        common += f'set_global_assignment -name SYSTEMVERILOG_FILE "{path}"\n'
    for macro in sorted(macros):
        common += f'set_global_assignment -name VERILOG_MACRO "{macro}"\n'
    for path, assignment in artifacts.items():
        relative = Path(os.path.relpath(path, out)).as_posix()
        common += f'set_global_assignment -name {assignment} "{relative}"\n'
    common += "\n".join(merged) + "\n"
    common += 'set_instance_assignment -name VIRTUAL_PIN ON -to {observed[*]}\n' + placement
    for revision in revisions:
        variant = base
        if revision != PROJECT:
            variant = implementation + (
                f"set_instance_assignment -name ENTITY_REBINDING persona_{revision[-1]} -to probe|slot -entity {PROJECT}\n"
            )
        (out / f"{revision}.qsf").write_text(
            common + variant + "set_global_assignment -name SDC_FILE static_probe.sdc\n", encoding="utf-8",
        )
    (out / f"{PROJECT}.qpf").write_text(
        "".join(f'PROJECT_REVISION = "{revision}"\n' for revision in revisions), encoding="utf-8",
    )
    evidence = {
        "device": "10AX048E4F29E3SG",
        "revisions": revisions,
        "package_pin_count": len(pins),
        "package_pins": pins,
        "virtual_jtag": {"pcie": 0, "sfp": 4, "si5338": 5, "ddr_a": 7, "ddr_b": 8},
        "direct_input_sha256": {os.path.relpath(path, out): digest(path) for path in artifacts},
    }
    (out / "preparation.json").write_text(json.dumps(evidence, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(f"Prepared {len(pins)} explicit package pin assignments in {out / f'{PROJECT}.qpf'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_dir", type=Path)
    parser.add_argument("--pcie", type=Path, required=True, help="generated native scatter project")
    parser.add_argument("--ddr", type=Path, required=True, help="generated dual DDR4-1600 project")
    parser.add_argument("--sfp", type=Path, required=True, help="generated sfp_gck0_156 project")
    parser.add_argument("--seed", type=int, default=3)
    parser.add_argument("--place", type=rectangle)
    parser.add_argument("--route", type=rectangle)
    args = parser.parse_args()
    if args.seed < 1:
        parser.error("the seed must be positive")
    if bool(args.place) != bool(args.route):
        parser.error("supply both --place and --route to generate PR revisions")
    if args.place:
        x1, y1, x2, y2 = args.place
        rx1, ry1, rx2, ry2 = args.route
        if not (rx1 <= x1 and ry1 <= y1 and x2 <= rx2 and y2 <= ry2):
            parser.error("the routing region must contain the placement region")
    compose(args)


if __name__ == "__main__":
    main()
