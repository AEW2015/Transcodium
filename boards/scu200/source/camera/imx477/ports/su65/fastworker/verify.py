#!/usr/bin/env python3
"""Rebuild and run the standalone fastworker checks with Icarus."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from table import HERE, START, END, DCT, rom


def compatible(text):
    # Icarus 12 requires unpacked array ports to have individual directions.
    # Use nets on continuously driven arrays and name the generated lane index.
    text = text.replace(", i_samples [", ", input logic signed [17:0] i_samples [")
    text = text.replace(", i_result [", ", output logic signed [17:0] i_result [")
    text = text.replace("for (genvar lane = 0; lane < N; lane++) begin : vector_lanes",
                        "for (genvar g = 0; g < N; g++) begin : vector_lanes\n        localparam integer lane=g;")
    text = re.sub(r"    logic signed (?=.*\[0:N-1\])", "    wire signed ", text)
    text = text.replace(", inv_col_q [0:N-1];", "; logic signed [17:0] inv_col_q [0:N-1];")
    return text.replace("wire signed [W-1:0] bank_result", "logic signed [W-1:0] bank_result")


def test(work,stage,asset,count):
    original=(stage/"rtl/common/av1_recon_plane.sv").read_text()
    worker=(HERE/"worker.sv").read_text()
    if worker[worker.index(START):worker.index(END)+len(END)]!=rom(asset):
        raise ValueError("Q80 table mismatch")
    (work/"original.sv").write_text(compatible(original))
    (work/"dct.sv").write_text(DCT["compile_rtl"](asset))
    (work/"serial.sv").write_text((HERE.parent/"worker.sv").read_text().replace(
        "module av1_block_recon_ddr (","module serial_reference (",1))
    driver=(HERE.parent/"wide/compare.sv").read_text().split("module compare;")[0]
    driver=driver.replace("parameter FAST=0","parameter FAST=0, parameter bit APPROX=0")
    driver=driver.replace("av1_block_recon_ddr dut","av1_block_recon_ddr #(.APPROX_DC(APPROX)) dut")
    (work/"exercise.sv").write_text(driver)
    compiler,sim=["iverilog"],["vvp"]

    def run(top,files,plusargs):
        subprocess.run(compiler+["-g2012","-s",top,"-o","test","dct.sv","original.sv",
                                HERE/"worker.sv"]+files,cwd=work,check=True)
        result=subprocess.run(sim+["test",plusargs],cwd=work,stdout=subprocess.PIPE,text=True)
        if result.returncode:
            raise RuntimeError(result.stdout)
        passed=next(line for line in result.stdout.splitlines() if line.startswith("PASS "))
        print(passed,flush=True)
        return {k:int(v) for k,v in re.findall(r"(\w+)=(\d+)",passed)}

    checks=[run("dc_test",[f"-Pdc_test.N={n}",f"-Pdc_test.APPROX={a}",
                           "exercise.sv",HERE/"dc_test.sv"],f"+count={count}")
            for n in [8,16] for a in [0,1]]
    mixed=run("compare",["serial.sv",HERE.parent/"wide/compare.sv"],"+tests=32")
    return dict(worker_sha256=hashlib.sha256(worker.encode()).hexdigest(),
                parallel_reference_sha256=hashlib.sha256(original.encode()).hexdigest(),
                uniform_and_mean=checks,serial_comparison=mixed)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",type=Path)
    parser.add_argument("--asset",type=Path,default=DCT["ASSETS"]/"generated_dct.sv")
    parser.add_argument("--count",type=int,default=511)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    if not 1<=args.count<=511:
        parser.error("count must be between 1 and 511")
    with TemporaryDirectory(dir=HERE) as tmp:
        data=test(Path(tmp),args.stage,args.asset,args.count)
    if args.out:
        args.out.write_text(json.dumps(data,indent=2)+"\n")
