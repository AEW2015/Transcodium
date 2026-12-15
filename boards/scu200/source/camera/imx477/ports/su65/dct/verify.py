#!/usr/bin/env python3
"""Differential RTL simulation and an optional Yosys UltraScale+ estimate."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from apply import ASSETS, HERE, MARKER, apply


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def compare(work, source, asset, vectors):
    staged = work/"rtl/common/av1_recon_plane.sv"
    staged.parent.mkdir(parents=True)
    copyfile(source/"rtl/common"/staged.name, staged)
    apply(work, asset)
    text = staged.read_text()
    apply(work, asset)
    if text != staged.read_text():
        raise ValueError("non-idempotent staging")
    serial = work/"serial.sv"
    serial.write_text(text[text.index(MARKER):])
    local = Path("/usr")
    ivl = Path(os.environ.get("SCU200_IVERILOG_ROOT", local))
    compile_cmd, run_cmd = ["iverilog"], ["vvp"]
    if os.getenv("SCU200_IVERILOG_ROOT"):
        lib = ivl/"lib/x86_64-linux-gnu/ivl"
        compile_cmd, run_cmd = [ivl/"bin/iverilog", "-B", lib], [ivl/"bin/vvp", "-M", lib]
    subprocess.run(compile_cmd + ["-g2012", "-s", "compare", "-o", "sim", serial, asset,
                                  HERE/"compare.sv"], cwd=work, check=True)
    output = subprocess.check_output(run_cmd + ["sim", f"+vectors={vectors}"], cwd=work, text=True)
    line = next(row for row in output.splitlines() if row.startswith("PASS "))
    counts = {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}
    return dict(reference_sha256=digest(asset), serial_sha256=digest(serial),
                testbench_sha256=digest(HERE/"compare.sv"), rtl=counts)


def estimate(work):
    local = Path("/usr")
    yosys = Path(os.environ.get("SCU200_YOSYS_ROOT", local))
    env = os.environ.copy()
    if (yosys/"bin/yosys").exists():
        env["PATH"] = str(yosys/"bin") + ":" + env["PATH"]
        env["LD_LIBRARY_PATH"] = str(yosys/"lib/x86_64-linux-gnu") + ":" + env.get("LD_LIBRARY_PATH", "")
    command = ("read_verilog -sv serial.sv; synth_xilinx -family xcup -top su65_dct "
               "-noiopad -noclkbuf -flatten; tee -o cells.json stat -json")
    subprocess.run(["yosys", "-q", "-p", command], env=env, cwd=work, check=True)
    data = json.loads((work/"cells.json").read_text())
    cells = data["design"]["num_cells_by_type"]
    return dict(tool=data["creator"], mapping="xcup proxy for isolated su65_dct",
                logic_luts=sum(cells.get(f"LUT{i}", 0) for i in range(1,7)), cells=cells)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path, help="existing staged SCU200 source, read only")
    p.add_argument("--asset", type=Path, default=ASSETS/"generated_dct.sv")
    p.add_argument("--vectors", type=int, default=2048, help="vectors per selector combination")
    p.add_argument("--estimate", action="store_true")
    p.add_argument("--export", type=Path, help="also save generated serial.sv for standalone synthesis")
    a = p.parse_args()
    with TemporaryDirectory(dir=HERE) as tmp:
        out = Path(tmp)
        result = compare(out, a.source, a.asset.resolve(), a.vectors)
        if a.estimate:
            result["estimate"] = estimate(out)
        if a.export:
            copyfile(out/"serial.sv", a.export)
    print(json.dumps(result, indent=2))
