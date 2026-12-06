#!/usr/bin/env python3
"""Recreate the Agilex 5 Modular ES codec project from HDL and IP parameters."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET


HERE = Path(__file__).resolve().parent
SOURCE = HERE / "design"
PART = "A5ED065BB32AE6SR0"
# Relative to the licensed Quartus installation's ip/altera directory.
LIBRARIES = {
    "vendor/rst_ctrl.sv": "intel_pcie/sm/tbed/rtl/rst_ctrl.sv",
    "vendor/fim_resync.sv": "intel_pcie/sm/tbed/rtl/fim_resync.sv",
    "bank2b/altera_reset_synchronizer.v": "merlin/altera_reset_controller/altera_reset_synchronizer.v",
    "bank2b/altera_std_synchronizer_nocut.v": "primitives/altera_std_synchronizer/altera_std_synchronizer_nocut.v",
}
SOURCE_LINE = re.compile(r"(?:set_global_assignment -name (?:SYSTEMVERILOG_FILE|VERILOG_FILE|SDC_FILE|QIP_FILE)|source) (\S+)$")


def source_list(root, instances):
    """Resolve this project's explicit QSF assignments and its HDL/SDC includes."""
    qsf = root / "codec_pio.qsf"
    refs = {m[1] for line in qsf.read_text().splitlines() if (m := SOURCE_LINE.fullmatch(line.strip()))}
    qips = {str(Path(stem) / (Path(stem).name + ".qip")) for stem in instances}
    if {name for name in refs if name.endswith(".qip")} != qips:
        raise ValueError("QSF IP assignments and ip-config.json disagree")
    if not set(LIBRARIES).issubset(refs):
        raise ValueError("QSF lacks a required Quartus library assignment")
    sources = refs - qips - LIBRARIES.keys() | {"codec_pio.qpf", "codec_pio.qsf"}
    for name in sorted(sources):
        path = root / name
        content = path.read_text()
        if path.suffix in (".sv", ".v"):
            for header in re.findall(r'^\s*`include "([^"]+)"', content, re.M):
                sources.add(str(Path(name).parent / header))
        elif path.suffix == ".sdc":
            for script in re.findall(r'^source \[file join \[file dirname \[info script\]\] ([^\]]+)\]', content, re.M):
                sources.add(str(Path(name).parent / script))
    for name in sources:
        if not (root / name).is_file():
            raise ValueError(f"missing project source: {root / name}")
    return sources, qips


def installed_tool(quartus, name):
    tool = quartus.parent / "qsys/bin" / name
    if not tool.is_file():
        raise ValueError(f"missing Platform Designer CLI: {tool}")
    return str(tool)


def run_tool(command, directory, log):
    print(f"Running {Path(command[0]).name} ({log.name})", flush=True)
    with log.open("w") as output:
        result = subprocess.run(command, cwd=directory, stdout=output, stderr=subprocess.STDOUT)
    error = r"^(?:[0-9.:]+\s+)?(?:Fatal |Internal )?Error(?:\s*\([0-9]+\))?:"
    if result.returncode or re.search(error, log.read_text(errors="replace"), re.M | re.I):
        raise ValueError(f"Quartus command failed, see {log}")


def verify_parameters(ip_file, expected):
    model = ET.parse(ip_file)
    params = {p.attrib["parameterId"]: p.findtext("{*}value", "") for p in
              model.findall(".//{*}altera_module_parameters/{*}parameters/{*}parameter")}

    for key, value in expected.items():
        if params.get(key) != value:
            raise ValueError(f"{ip_file.name}: requested {key}={value!r}, resolved {params.get(key)!r}")


def verify_project(root, instances):
    sources, qips = source_list(root, instances)
    for name in set(LIBRARIES) | qips:
        if not (root / name).is_file() or (root / name).stat().st_size == 0:
            raise ValueError(f"missing generated or library input: {root / name}")
    for stem, config in instances.items():
        base = root / stem
        verify_parameters(base.with_suffix(".ip"), config["parameters"])
        qip = base / (base.name + ".qip")
        assignments = qip.read_text()
        component = f'-name IP_TOP_LEVEL_COMPONENT_NAME "{config["component"]}"'
        if component not in assignments or '-name IP_TARGETED_DEVICE_FAMILY "Agilex 5"' not in assignments:
            raise ValueError(f"unexpected catalog component or family in {qip}")
        targets = re.findall(r'-name IP_TARGETED_PART_TRAIT "DEVICE::([^"]+)"', assignments)
        if any(part != PART for part in targets):
            raise ValueError(f"unexpected target part in {qip}: {targets}")
        assets = re.findall(r'\[file join \$::quartus\(qip_path\) "([^"]+)"\]', assignments)
        if not any(asset in {f"synth/{base.name}.v", f"synth/{base.name}.sv"} for asset in assets):
            raise ValueError(f"missing synthesis wrapper assignment in {qip}")
        for asset in set(assets):
            if not (base / asset).is_file():
                raise ValueError(f"missing asset referenced by {qip}: {asset}")
    print(f"Verified {len(sources)} project sources, {len(LIBRARIES)} library files and {len(qips)} configured IPs.")


def create(destination, quartus, instances):
    sources, _ = source_list(SOURCE, instances)
    library = quartus.parent / "ip/altera"
    for name in LIBRARIES.values():
        if not (library / name).is_file():
            raise ValueError(f"missing Quartus library source: {library / name}")
    deploy = installed_tool(quartus, "ip-deploy")
    generate = installed_tool(quartus, "qsys-generate")
    # Reserve a fresh path. Leave diagnostics there if a vendor command fails.
    destination.mkdir(parents=True, exist_ok=False)
    inputs = {name: SOURCE / name for name in sources}
    inputs.update({name: library / origin for name, origin in LIBRARIES.items()})
    for name, origin in sorted(inputs.items()):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin, target)
    logs = destination / "logs"
    logs.mkdir()
    for stem, config in instances.items():
        path = destination / stem
        path.parent.mkdir(parents=True, exist_ok=True)
        command = [deploy, f"--component-name={config['component']}", f"--output-name={path.name}",
                   f"--output-directory={path.parent}", f"--part={PART}"]
        command.extend(f"--component-parameter={key}={value}" for key, value in config["parameters"].items())
        run_tool(command, destination, logs / f"{path.name}-deploy.log")
        ip_file = path.with_suffix(".ip")
        verify_parameters(ip_file, config["parameters"])
        run_tool([generate, str(ip_file), "--synthesis=VERILOG", f"--part={PART}", "--bypass-quartus-project"],
                 destination, logs / f"{path.name}-generate.log")
    verify_project(destination, instances)
    print(f"Created {destination / 'codec_pio.qpf'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list the project sources, catalog IP and installed HDL")
    verify = commands.add_parser("verify", help="check the source checkout or a recreated project")
    verify.add_argument("directory", nargs="?", type=Path)
    build = commands.add_parser("create", help="deploy and generate the six IPs in a fresh build directory")
    build.add_argument("destination", type=Path)
    build.add_argument("--quartus-rootdir", default=os.environ.get("QUARTUS_ROOTDIR"), type=Path,
                       help="Quartus installation's quartus directory (defaults to QUARTUS_ROOTDIR)")
    args = parser.parse_args()
    instances = json.loads((HERE / "ip-config.json").read_text())
    if args.command == "create":
        if not args.quartus_rootdir:
            build.error("set QUARTUS_ROOTDIR or provide --quartus-rootdir")
        create(args.destination.resolve(), args.quartus_rootdir.resolve(), instances)
    elif args.command == "verify" and args.directory:
        verify_project(args.directory, instances)
    else:
        sources, _ = source_list(SOURCE, instances)
        if args.command == "list":
            for name in sorted(sources):
                print(f"source\t{name}")
            for name, origin in LIBRARIES.items():
                print(f"library\t{name}\t{origin}")
            for name, config in instances.items():
                print(f"catalog\t{name}\t{config['component']}")
        else:
            print(f"Verified {len(sources)} project source files and {len(instances)} IP assignments.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ET.ParseError) as error:
        sys.exit(str(error))
