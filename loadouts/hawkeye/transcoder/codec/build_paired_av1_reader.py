#!/usr/bin/env python3
"""Compare the eight-credit 2-byte reader with the same 2-byte AV1 core."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

from replay_prores import digest, replace, save_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--build", type=Path, required=True, help="The unchanged paired-entropy build")
    args = parser.parse_args()
    base, out = args.build.resolve(), args.out.resolve()
    pinned_sources, sources = base / "sources", out / "sources"
    baseline = json.loads((base / "build-inputs.json").read_text())
    initial = {path.name: digest(path) for path in pinned_sources.iterdir()}
    if initial != baseline["built_sources"]:
        raise ValueError("The pinned baseline sources changed")
    shutil.copytree(pinned_sources, sources)

    reader = Path(__file__).resolve().with_name("prores_hd_axi_reader_pair.sv")
    target = sources / "prores_hd_axi_reader.sv"
    target.write_text(reader.read_text().replace("module prores_hd_axi_reader_pair (", "module prores_hd_axi_reader ("))
    top = sources / "prores_memory_av1.sv"
    contents = replace(top.read_text(), "logic [7:0] write_value, first_pixel;\n    logic have_first, pair_ready;",
                       "logic [15:0] write_value;")
    original = """    // A stalled FIFO may leave the first byte in this register until its
    // partner and FIFO space are available. Every planar row is even-sized.
    assign write_ready = !have_first || pair_ready;
    always_ff @(posedge memory_clk) begin
        if (memory_rst) begin
            have_first <= 0;
        end else if (write_pixel && write_ready) begin
            have_first <= !have_first;
            if (!have_first) first_pixel <= write_value;
        end
    end
"""
    contents = replace(contents, original, "")
    contents = replace(contents, ".w_valid(write_pixel && have_first),.w_ready(pair_ready)",
                       ".w_valid(write_pixel),.w_ready(write_ready)")
    contents = replace(contents, ".w_data({write_last,write_value,first_pixel})", ".w_data({write_last,write_value})")
    top.write_text(contents)
    harness = sources / "concurrent_tb.cpp"
    harness.write_text(replace(harness.read_text(),
                               "require(reader_frame&&a.length==0&&reads[2].size()<4,",
                               "require(reader_frame&&a.length==0&&reads[2].size()<8,"))

    built = {path.name: digest(path) for path in sources.iterdir()}
    if {name for name in built if initial[name] != built[name]} != {top.name, target.name, harness.name}:
        raise ValueError("Only the HD reader, its FIFO source and the harness credit limit should change")
    command = [str(sources / Path(arg).name) if Path(arg).parent == pinned_sources else arg for arg in baseline["command"]]
    command[command.index("--Mdir") + 1] = str(out / "obj")
    save_json(out / "build-inputs.json", {"command": command, "control_sources": initial, "built_sources": built})
    tool = Path(command[0])
    env = dict(os.environ)
    share = tool.parents[1] / "share" / "verilator"
    if share.is_dir():
        env.setdefault("VERILATOR_ROOT", str(share))
        env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("wb") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)


if __name__ == "__main__":
    main()
