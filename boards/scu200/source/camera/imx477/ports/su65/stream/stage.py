#!/usr/bin/env python3
"""Build a standalone SU65 intra stream RTL tree. Never modify the paired build."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from camera.stage import stage as camera_stage
from writer.apply import stage as writer_stage

HERE = Path(__file__).resolve().parent
PORTS = HERE.parents[1]
SOURCE = PORTS.parents[2]
ASSETS = Path(os.getenv("SCU200_AV1_FIXED_ASSETS",
                        SOURCE / "work/av1-full-picture/xsim")).expanduser().resolve()


def section(src, start, end):
    if src.count(start) != 1 or src.count(end) != 1:
        raise ValueError(f"Unexpected quality90 source near {start!r} or {end!r}")
    return src[src.index(start):src.index(end)].rstrip()


def stage(out):
    for required in ("generated_dct.sv", "fixed-cdfs.hex"):
        if not (ASSETS / required).is_file():
            raise SystemExit(f"Missing {required} in {ASSETS}. Set SCU200_AV1_FIXED_ASSETS.")
    out.mkdir(parents=True, exist_ok=False)
    rtl = out / "rtl"
    rtl.mkdir()
    with TemporaryDirectory(dir=out) as tmp:
        # Use the parent preparation script and arithmetic overlays only
        # to generate dependencies. Never add the paired shell to the file set.
        baseline = Path(tmp)
        env = dict(os.environ, SCU200_AV1_FIXED_ASSETS=str(ASSETS))
        env.setdefault("SCU200_CAM5_SOURCE", str(SOURCE))
        subprocess.run([sys.executable, "-B", PORTS / "prepare.py", baseline, "--mode",
                        "paired-fast", "--store", "bram192", "--tiles", "1",
                        "--fabric", "split", "--dct", "quality90g30", "--stage", "route",
                        "--read-window", "1"],
                       check=True, env=env)
        common = baseline / "rtl/common"
        for name in ("av1_tile_coeff_queue", "av1_fixed_tile", "av1_residual_tile",
                     "av1_adaptive_tile", "av1_dct_coeff_tokens", "av1_cdf_bank", "entropy_step"):
            shutil.copyfile(common / f"{name}.sv", rtl / f"{name}.sv")
        writer_stage(rtl)
        old = (common / "av1_block_recon_ddr.sv").read_text()
        worker = (HERE / "intra_worker.sv").read_text()
        worker = worker.replace("    // @TRANSFORM@", section(old,
            "    // One spatial average", "    // Transpose groups"))
        worker = worker.replace("                // @PASSES@", section(old,
            "                AVERAGE: begin", "                EMIT: begin"))
        (rtl / "su65_intra_worker.sv").write_text(worker)
        quant = section((common / "av1_recon_plane.sv").read_text(),
                        "module quant_lane (", "module recon_plane #")
        (rtl / "quant_lane.sv").write_text("`timescale 1ns/1ps\n" + quant + "\n")
        shutil.copyfile(ASSETS / "generated_dct.sv", rtl / "generated_dct.sv")
        camera_stage(baseline / "camera", out / "camera")
    for name in ("su65_av1_stream.sv", "strip_store.sv"):
        shutil.copyfile(HERE / name, rtl / name)
    shutil.copyfile(HERE / "imx477_av1_stream.sv", out / "camera/rtl/imx477_av1_stream.sv")
    (out / "host").mkdir()
    shutil.copyfile(HERE / "host/pack.py", out / "host/pack.py")
    files = [f for f in sorted(out.rglob("*")) if f.is_file()]
    (out / "source.sha256").write_text("".join(
        f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(out)}\n" for f in files))
    print("Staged", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="new directory")
    stage(parser.parse_args().out.resolve())
