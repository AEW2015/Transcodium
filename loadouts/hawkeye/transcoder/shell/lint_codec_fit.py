#!/usr/bin/env python3
"""Elaborate a staged revision with Verilator and port-only vendor IP stubs."""

import argparse
import os
from pathlib import Path
import re
import shlex
import subprocess

from prepare_codec_fit import PROJECT, qsf_files
from prepare_static_probe import top_ports


JTAG = '''module sld_virtual_jtag #(
    parameter sld_auto_instance_index = "NO",
    parameter int sld_instance_index = 0,
    parameter int sld_ir_width = 1
) (
    output wire tck, tdi, virtual_state_cdr, virtual_state_sdr, virtual_state_udr,
    input wire tdo,
    output wire [sld_ir_width-1:0] ir_in,
    input wire [sld_ir_width-1:0] ir_out
);
endmodule
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_dir", type=Path)
    parser.add_argument("--revision", default=PROJECT)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    project = args.project_dir.resolve(strict=True)
    lines, files = qsf_files(project, args.revision)
    includes, macros, rtl = [], [], []
    stubs = [JTAG]
    for line in lines:
        if line.startswith("set_global_assignment -name SEARCH_PATH "):
            includes.append(f"-I{(project / shlex.split(line)[-1]).resolve(strict=True)}")
        if line.startswith("set_global_assignment -name VERILOG_MACRO "):
            macros.append("-D" + shlex.split(line)[-1])
    lint = project / f"lint-{args.revision}"
    lint.mkdir(exist_ok=True)
    qip_stubs = lint / "ip_ports.sv"
    for path, kind in files.items():
        if kind == "QIP_FILE":
            wrapper = path.parent / "synth" / f"{path.stem}.v"
            if not wrapper.is_file():
                wrapper = wrapper.with_suffix(".sv")
            ports = top_ports(wrapper.read_text(encoding="utf-8"), path.stem)
            declarations = ",\n".join(f"    {decl} {port}" for port, decl in ports.items())
            stubs.append(f"module {path.stem} (\n{declarations}\n);\nendmodule\n")
        else:
            rtl.append(path)
    qip_stubs.write_text("\n".join(stubs), encoding="utf-8")

    rebind = next((shlex.split(line)[3] for line in lines if "-name ENTITY_REBINDING " in line), None)
    if rebind and rebind != "hawkeye_prores_persona":
        top = project / f"{PROJECT}.sv"
        substituted = lint / top.name
        substituted.write_text(top.read_text(encoding="utf-8").replace("hawkeye_prores_persona codec_region", f"{rebind} codec_region"),
                               encoding="utf-8")
        rtl = [substituted if path == top else path for path in rtl]

    tool = Path(args.verilator)
    env = dict(os.environ)
    if tool.is_absolute():
        runtime = tool.parents[1] / "share/verilator"
        if runtime.is_dir():
            env.setdefault("VERILATOR_ROOT", str(runtime))
            env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    command = [str(tool), "--lint-only", "--top-module", PROJECT, "-Wno-fatal",
               *macros, *includes, str(qip_stubs), *map(str, rtl)]
    with (lint / "verilator.log").open("w", encoding="utf-8") as log:
        result = subprocess.run(command, env=env, text=True, stdout=log, stderr=subprocess.STDOUT)
    print(f"Verilator {args.revision} exit={result.returncode}; report {lint / 'verilator.log'}")
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
