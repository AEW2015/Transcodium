#!/usr/bin/env python3
"""Make a clean SU45P project tree, including the generated Q80 transform."""
import argparse
import hashlib
import os
from pathlib import Path
from runpy import run_path
import shutil

HERE = Path(__file__).resolve().parent
SU65 = HERE.parent / "su65"
CAMERA = HERE.parents[1] / "rtl"
COMMON = HERE.parents[3] / "rtl/common"
DCT_SHA256 = "8f455750457d68ee217b5afd5b652d23a63da29a4ddf42d6d98e941261668654"


def stage(destination: Path):
    """Stage the design once, without copying any other build products."""
    assets = os.environ.get("SCU200_AV1_FIXED_ASSETS")
    if not assets:
        raise SystemExit("Set SCU200_AV1_FIXED_ASSETS to the output of ports/assets.sh")
    dct = Path(assets) / "generated_dct.sv"
    if hashlib.sha256(dct.read_bytes()).hexdigest() != DCT_SHA256:
        raise ValueError(f"Unexpected Q80 transform in {dct}")
    # Use the same pinned Q80 contexts and packers as the reduced profile.
    compact = run_path(str(SU65 / "entropy/apply.py"))["compact_cdf"]
    packed = run_path(str(SU65 / "fastentropy/apply.py"))["packed_cdf"]
    bank = packed(compact((COMMON / "av1_cdf_bank.sv").read_text()))
    inputs = {
        "camera/rtl/imx477_av1_source.sv": CAMERA / "imx477_av1_source.sv",
        "camera/rtl/imx477_compact_demosaic.sv": CAMERA / "imx477_compact_demosaic.sv",
        "camera/rtl/imx477_stream_camera.sv": SU65 / "stream/camera/imx477_stream_camera.sv",
        "rtl/av1_dct_coeff_tokens.sv": SU65 / "quality90/entropy/tokens.sv",
        "rtl/entropy_step.sv": COMMON / "entropy_step.sv",
        "rtl/tile_bytes.sv": SU65 / "stream/writer/tile_bytes.sv",
        "rtl/generated_dct.sv": dct,
    }
    for pattern in ("camera/rtl/*.v", "camera/rtl/*.sv", "camera/*.tcl", "rtl/*.sv",
                    "host/pack.py", "camera_top.sv", "camera.xdc", "ip.tcl", "route.tcl",
                    "profile.txt", "base-*.txt"):
        for path in HERE.glob(pattern):
            inputs[path.relative_to(HERE).as_posix()] = path
    destination.mkdir(parents=True)
    for name, path in inputs.items():
        target = destination / name
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(path, target)
    (destination / "rtl/av1_cdf_bank.sv").write_text(bank)
    with (destination / "source.sha256").open("x") as manifest:
        for name in sorted([*inputs, "rtl/av1_cdf_bank.sv"]):
            digest = hashlib.sha256((destination / name).read_bytes()).hexdigest()
            print(digest, name, sep="  ", file=manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New directory")
    stage(parser.parse_args().destination)
