#!/usr/bin/env python3
"""Build a codec datapath variant from an exact verified ProRes replay build."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
VARIANTS = {
    "wide-input": {"av1_dc_gop1080.sv", "prores_hd_axi_reader.sv", "prores_memory_av1.sv"},
    "read-ahead": {"concurrent_tb.cpp", "prores_hd_axi_reader.sv"},
    "parallel-slices": {"prores_frame_decode.sv", "prores_frame_decode_worker.sv"},
    "split-cache": {"prores_frame_decode.sv", "prores_frame_half_nv12.sv", "prores_packet_ddr.sv"},
    "skip-headers": {"prores_uhd_parser.sv", "prores_frame_decode_worker.sv"},
    "four-workers": {"prores_frame_decode.sv", "prores_frame_decode_worker.sv", "prores_frame_half_nv12.sv",
                     "prores_packet_ddr.sv", "prores_uhd_parser.sv"},
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def source_hashes(directory):
    return {path.name: digest(path) for path in sorted(directory.iterdir())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="paired replay build or four-byte AV1 build for read-ahead")
    parser.add_argument("output", type=Path, help="new build directory")
    parser.add_argument("--jobs", default=2, type=int)
    parser.add_argument("--variant", choices=VARIANTS, default="wide-input")
    args = parser.parse_args()
    base = args.base.resolve()
    out = args.output.resolve()

    manifest = json.loads((base / "build-inputs.json").read_text())
    original = base / "sources"
    initial = source_hashes(original)
    if initial != manifest["built_sources"]:
        raise ValueError("The staged donor build differs from its source receipt")
    out.mkdir(parents=True)
    source = out / "sources"
    shutil.copytree(original, source)
    patch_dir = HERE if args.variant in ("wide-input", "read-ahead") else HERE.parent / "prores"
    patch_name = "worker" if args.variant == "parallel-slices" else args.variant
    patch = patch_dir / (patch_name + ".patch")
    with patch.open("rb") as changes:
        subprocess.run(["patch", "--batch", "--fuzz=0", "-p1"], cwd=source, stdin=changes, check=True)
    if args.variant == "read-ahead":
        harness = source / "concurrent_tb.cpp"
        contents = harness.read_text()
        old_limit = 'reads[2].size()<4,"HD reader exceeded its credit or burst contract"'
        if contents.count(old_limit) != 1:
            raise ValueError("The HD reader credit check changed in the replay testbench")
        harness.write_text(contents.replace(old_limit, old_limit.replace("size()<4", "size()<8")))
    if args.variant == "parallel-slices":
        frame = source / "prores_frame_decode.sv"
        worker = source / "prores_frame_decode_worker.sv"
        frame.rename(worker)
        shutil.copyfile(patch.with_name(frame.name), frame)
    built = source_hashes(source)
    if set(initial) - set(built) or {name for name in built if built[name] != initial.get(name)} != VARIANTS[args.variant]:
        raise ValueError("The experiment changed an unexpected source set")

    command = [str(source / Path(arg).name) if Path(arg).parent == original else arg for arg in manifest["command"]]
    if args.variant == "parallel-slices":
        command.insert(command.index(str(source / "prores_frame_decode.sv")), str(worker))
    command[command.index("--Mdir") + 1] = str(out / "obj")
    command[command.index("-j") + 1] = str(args.jobs)
    tool = Path(command[0])
    env = dict(os.environ)
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    receipt = {"command": command, "control_sources": initial, "built_sources": built,
               "base_receipt_sha256": digest(base / "build-inputs.json"), "patch_sha256": digest(patch)}
    (out / "build-inputs.json").write_text(json.dumps(receipt, indent=2) + "\n")
    with (out / "build.log").open("w") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)


if __name__ == "__main__":
    main()
