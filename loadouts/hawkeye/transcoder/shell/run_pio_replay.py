#!/usr/bin/env python3
"""Run the generated board top with native PCIe and two simulated EMIF buses."""

import argparse
from pathlib import Path
import shlex
import subprocess

from prepare_codec_emif import AXI_PORTS, instance
from prepare_codec_fit import PROJECT, qsf_files


HERE = Path(__file__).resolve().parent


def synthetic_persona(project, output):
    original = (project / "hawkeye_prores_persona.sv").read_text(encoding="utf-8")
    header = original.split("\n);", 1)[0] + "\n);\n"
    body = '''    always_ff @(posedge clk_125m) begin
        identity_valid <= !persona_reset;
        identity_persona_id <= persona_reset ? 32'd0 : 32'd1;
    end
    assign recovery_required = 0;
'''
    for lane, bank in enumerate(("a", "b")):
        base = lane * 0x40000000
        body += instance("pio_persona_bfm", f"{bank}_codec", {
            "clk": "clk_125m", "reset": "persona_reset", "quiesce": "persona_quiesce",
            "command": f"persona_command[{lane}]", "command_valid": f"persona_command_valid[{lane}]",
            "command_ready": f"persona_command_ready[{lane}]", "force_keyframe": f"force_keyframe[{lane}]",
            "result": f"persona_result[{lane}]", "result_valid": f"persona_result_valid[{lane}]",
            "release_tag": f"persona_release_tag[{lane}]", "release_valid": f"persona_release_valid[{lane}]",
            "quiesced": f"persona_idle[{lane}]",
        }, f" #(.BASE(64'h{base:016x}))")
        for name, declaration in AXI_PORTS.items():
            if declaration.startswith("input wire"):
                body += f"    assign slot_{bank}_{name} = '0;\n"
    path = output / "synthetic_persona.sv"
    path.write_text(header + body + "endmodule\n", encoding="utf-8")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="staged --host-mailbox --streams 2 fit without --pr-ip")
    parser.add_argument("codec_sources", type=Path, help="the original --codec source bundle")
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--vvp", default="vvp")
    parser.add_argument("--ivl", type=Path, help="optional Icarus tool and runtime module directory")
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    codec_sources = args.codec_sources.resolve(strict=True) / "sources"
    assignments, files = qsf_files(project, PROJECT)
    output = project / "pio-replay"
    output.mkdir(exist_ok=True)
    model = synthetic_persona(project, output)
    sources = [path for path, assignment in files.items() if assignment != "QIP_FILE"
               and not path.is_relative_to(codec_sources)
               and path.name not in {"hawkeye_prores_persona.sv", "prores_av1_persona_lane.sv"}]
    testbench = [HERE / x for x in ("pio_persona_bfm.sv", "pio_emif_bfm.sv", "arria10_pr_avmm_bfm.sv",
                                    "hawkeye_pio_replay_tb.sv")]
    binary = output / "replay.vvp"
    compile_args = [args.iverilog]
    run_args = [args.vvp]
    if args.ivl:
        compile_args.extend(("-B", str(args.ivl)))
        run_args.extend(("-M", str(args.ivl)))
    for line in assignments:
        if line.startswith("set_global_assignment -name VERILOG_MACRO "):
            compile_args.append("-D" + shlex.split(line)[-1])
        elif line.startswith("set_global_assignment -name SEARCH_PATH "):
            compile_args.append("-I" + str(project / shlex.split(line)[-1]))
    compile_args += ["-g2012", "-i",
                     "-s", "hawkeye_pio_replay_tb", "-o", str(binary), *map(str, sources + [model] + testbench)]
    compile_report = output / "compile.log"
    with compile_report.open("w", encoding="utf-8") as log:
        compiled = subprocess.run(compile_args, stdout=log, stderr=subprocess.STDOUT)
    if compiled.returncode:
        raise SystemExit(f"Icarus compile exited {compiled.returncode}; inspect {compile_report}")
    result = subprocess.run(run_args + [str(binary)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (output / "replay.log").write_text(result.stdout, encoding="utf-8")
    print(result.stdout, end="")
    if result.returncode or "HAWKEYE_PIO_REPLAY_PASS " not in result.stdout:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
