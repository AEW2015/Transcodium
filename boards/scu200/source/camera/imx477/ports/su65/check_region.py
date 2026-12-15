#!/usr/bin/env python3
"""Audit the encoder OOC checkpoint from the SCU200 Vivado 2026.2 flow."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile


def inspect(candidate):
    runs = "work/*/codec/project/*.runs/*uhd_transcode*_synth_1"
    checkpoint, = candidate.glob(runs + "/*uhd_transcode*.dcp")
    with ZipFile(checkpoint) as archive:
        edif, = [name for name in archive.namelist() if name.endswith(".edf")]
        data = archive.read(edif)
    if data.startswith(b"\x28\xb5\x2f\xfd"):
        data = subprocess.run(["zstd", "-dqc"], input=data, stdout=subprocess.PIPE,
                              check=True).stdout
    if b"(edif " not in data or b"_av1_windowed_word_ddr " not in data:
        raise ValueError(f"{checkpoint} has no recognizable window controller")
    cells = re.findall(rb"\(instance (?:\(rename )?([^\s]+).*?\(cellref (\w+)", data)

    def instances(prefix, primitive):
        return [key.decode() for key, kind in cells
                if key.startswith(prefix) and kind.startswith(primitive)]

    regs = instances(b"resident_region_reg", b"FD")
    tags = instances(b"window_region_reg", b"RAM")
    bases = instances(b"destination_base_reg", b"FD")
    single = "bank < 1;" in (candidate/"rtl/common/av1_window_store.sv").read_text()
    if (candidate/"profile.txt").read_text().split()[1] == "mixed192":
        single = False
    # These are structure checks for this pinned build. The window covers
    # one of 15 x 17 regions, requiring four X and five Y bits. Paired
    # buffers also carry the two surface-selection bits on the output.
    return dict(candidate=candidate.name,
                checkpoint_sha256=hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
                single_window=single, tag_registers=regs, tag_rams=tags,
                destination_registers=bases,
                passed=(len(regs) == 9 if single else len(tags) >= 5) and len(bases) >= 11)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidates", type=Path, nargs="+")
    args = parser.parse_args()
    results = [inspect(c) for c in args.candidates]
    print(json.dumps(results, indent=2))
    raise SystemExit(0 if all(row["passed"] for row in results) else 1)
