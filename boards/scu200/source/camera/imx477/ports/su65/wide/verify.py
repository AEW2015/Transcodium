#!/usr/bin/env python3
"""Compare the eight-lane worker to the serial worker, optionally map with Yosys."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
DCT = runpy.run_path(str(HERE.parent/"dct/apply.py"))


def column_limits(asset):
    """Propagate conservative absolute bounds through the forward columns."""
    limits = {}
    for n, shift in ((8, 1), (16, 2)):
        bounds = [255*4]*n
        for stage in DCT["instructions"](asset.read_text(), n, False, 13):
            bounds = [(sum(abs(c)*bounds[i] for i, c in terms) + 4096) >> 13
                      for _, terms in stage]
            assert max(bounds) < (1<<17)
        limit = (max(bounds)+(1<<(shift-1))) >> shift
        assert limit < (1<<15)
        limits[str(n)] = limit
    return limits


def simulate(work, blocks):
    root = Path("/usr")
    ivl = Path(os.environ.get("SCU200_IVERILOG_ROOT", root))
    compiler, sim = ["iverilog"], ["vvp"]
    if os.getenv("SCU200_IVERILOG_ROOT"):
        lib = ivl/"lib/x86_64-linux-gnu/ivl"
        compiler, sim = [ivl/"bin/iverilog","-B",lib], [ivl/"bin/vvp","-M",lib]
    subprocess.run(compiler + ["-g2012", "-s", "compare", "-o", "test", "dct.sv", "serial.sv",
                               HERE/"worker.sv", HERE/"compare.sv"], cwd=work, check=True)
    output = subprocess.check_output(sim + ["test", f"+tests={blocks}"], cwd=work, text=True)
    line = next(line for line in output.splitlines() if line.startswith("PASS "))
    values = {k: int(v) for k,v in re.findall(r"(\w+)=(\d+)",line)}
    for kind in ("serial", "wide"):
        values[kind+"_yuv"] = values[kind+"_y"] + 2*values[kind+"_uv"]
    return values


def estimate(work):
    # Only the Q80 table from the wrapper is specialized here.
    text = (HERE/"worker.sv").read_text()
    start = text.index("    input logic [14:0] round_dc")
    text = text[:start]+text[text.index("\n",start):]
    constants = ("    localparam logic [14:0] round_dc=37, round_ac=43, quant_dc=885, "
                 "quant_ac=753, dequant_dc=74, dequant_ac=87;\n")
    (work/"fixed.sv").write_text(text.replace("    typedef enum", constants+"    typedef enum",1))
    local = Path("/usr")
    root = Path(os.environ.get("SCU200_YOSYS_ROOT", local))
    env = os.environ.copy()
    if (root/"bin/yosys").exists():
        env["PATH"] = str(root/"bin") + ":" + env["PATH"]
        env["LD_LIBRARY_PATH"] = str(root/"lib/x86_64-linux-gnu")+":"+env.get("LD_LIBRARY_PATH","")
    flow = ("read_verilog -sv dct.sv fixed.sv; synth_xilinx -family xcup "
            "-top av1_block_recon_ddr -noiopad -noclkbuf -flatten; tee -o cells.json stat -json")
    subprocess.run(["yosys","-q","-p",flow],cwd=work,env=env,check=True)
    data = json.loads((work/"cells.json").read_text())
    cells = data["design"]["num_cells_by_type"]
    logic = sum(cells.get(f"LUT{i}",0) for i in range(1,7))
    return dict(tool=data["creator"], mapping="xcup isolated worker, fixed Q80",
                logic_luts=logic, cells=cells)


def run(work, stage, asset, blocks, synth):
    from hashlib import sha256
    plane = (stage/"rtl/common/av1_recon_plane.sv").read_text()
    start = plane.index("module quant_lane")
    quant = plane[start:plane.index("endmodule",start)+len("endmodule")]
    (work/"dct.sv").write_text("`timescale 1ns/1ps\n"+quant+"\n"+DCT["compile_rtl"](asset))
    serial = (HERE.parent/"worker.sv").read_text().replace("module av1_block_recon_ddr (",
                                                           "module serial_reference (",1)
    (work/"serial.sv").write_text(serial)
    inputs = [HERE/"worker.sv", HERE/"compare.sv", work/"dct.sv", work/"serial.sv"]
    hashes = {p.name:sha256(p.read_bytes()).hexdigest() for p in inputs}
    limits = column_limits(asset)
    result = dict(input_sha256=hashes, max_abs_fwd_col_bound=limits, rtl=simulate(work,blocks))
    if synth:
        result["estimate"] = estimate(work)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path,help="staged source with the original quant_lane, read only")
    p.add_argument("--asset",type=Path,default=DCT["ASSETS"]/"generated_dct.sv")
    p.add_argument("--blocks",type=int,default=192)
    p.add_argument("--estimate",action="store_true")
    args=p.parse_args()
    if args.blocks < 4:
        p.error("need at least four blocks")
    with TemporaryDirectory(dir=HERE) as tmp:
        print(json.dumps(run(Path(tmp),args.source,args.asset,args.blocks,args.estimate),indent=2))
