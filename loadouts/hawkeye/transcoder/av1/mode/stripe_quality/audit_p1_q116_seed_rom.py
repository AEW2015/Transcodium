#!/usr/bin/env python3
"""Verify the q116 seed ROM data and the logical depth behind Quartus warning 127004."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re

from stage_p1_wide_av1 import sha


RTL = "codec-rtl/p1-stripe"
HEX = "p1_av1_coeff_cdf_small_seeds.hex"
CDF_SHA = "6ff8417f3c991b09d993e83b74a0dc914c94c4263f2b793211a63a721e3fd625"
HEX_SHA = "03aa6783c51c558a428fbf00786b705b086a2890a28bf84115ceee792070e5f0"
ACTIVE_DEPTH = 1088


def audit(project, log):
    source = (project / RTL / "av1_coeff_cdf.sv").read_bytes()
    source_hex = (project / HEX).read_bytes()
    if (sha(source), sha(source_hex)) != (CDF_SHA, HEX_SHA):
        raise ValueError("the exact q116 seed RTL or initialization hex differs")

    compiled = log.read_text()
    instances = re.findall(r'(?m)^.*Inferred altsyncram megafunction.*"([^"\n]*\|small_seed_rom_rtl_0)"[^\n]*\n'
                           r"((?: *Info \(286033\):[^\n]*\n)+)", compiled)
    tiles = [re.search(r"tiles\[(\d)\]", name).group(1) for name, _ in instances]
    if sorted(tiles) != ["0", "1"]:
        raise ValueError("expected one inferred small seed ROM for each q116 tile")
    files = set()
    for _, parameters in instances:
        for expected in ("OPERATION_MODE set to ROM", "WIDTH_A set to 48", "WIDTHAD_A set to 11",
                         "NUMWORDS_A set to 1088", "RAM_BLOCK_TYPE set to M20K"):
            if expected not in parameters:
                raise ValueError(f"the seed ROM lacks {expected}")
        files.add(re.search(r"INIT_FILE set to (\S+)", parameters).group(1))
    mif_name, = files
    mif = (project / mif_name).read_bytes()
    if any(header not in mif for header in (b"WIDTH=48;", b"DEPTH=2048;", b"ADDRESS_RADIX=UNS;", b"DATA_RADIX=BIN;")):
        raise ValueError("the exact seed MIF header differs")
    image = sorted((int(address), int(word, 2))
                   for address, word in re.findall(rb"(?m)^\s*(\d+)\s*:\s*([01]{48});", mif))
    original = (project / RTL / "av1_coeff_cdf_defaults.svh").read_bytes()
    table = [(int(address), int(word, 16))
             for address, word in re.findall(rb"11'd(\d+): return 48'h([0-9a-f]{12});", original)]
    if image != table or image != list(enumerate(int(word, 16) for word in source_hex.splitlines())):
        raise ValueError("generated MIF words differ from the original CDF table or verified hex")
    if [index for index, _ in image] != list(range(ACTIVE_DEPTH)):
        raise ValueError("expected exactly the 1,088 active seed rows in the generated MIF")

    warning = re.search(r"(?m)^Critical Warning \(127004\): Memory depth \(1088\).*depth \(2048\).*"
                        + re.escape(mif_name) + r'.*truncated.*File: .*?(/tmp-clearbox/\S+\.tdf) Line:', compiled)
    if warning is None or "Addresses ranging from 1088 to 2047 are not initialized" not in compiled:
        raise ValueError("missing the exact seed adapter truncation and padding diagnostics")
    adapter = (project / warning[1].lstrip("/")).read_bytes()
    depths = re.findall(rb"PORT_A_LOGICAL_RAM_DEPTH\s*=\s*(\d+)", adapter)
    if not depths or set(depths) != {b"1088"} or mif_name.encode() not in adapter:
        raise ValueError("the generated RAM cells differ from the 1,088-row logical seed ROM")
    prep = json.loads((project / "preparation.json").read_text())
    return {
        "base_id": prep["expected_base_id"],
        "rtl_sha256": CDF_SHA,
        "original_cdf_table_sha256": sha(original),
        "seed_hex_sha256": HEX_SHA,
        "generated_mif_sha256": sha(mif),
        "generated_adapter_sha256": sha(adapter),
        "seed_rom_instances": [name for name, _ in instances],
        "rom_mode": "M20K ROM",
        "data_bits": 48,
        "address_bits": 11,
        "mif_declared_depth": 2048,
        "logical_depth": ACTIVE_DEPTH,
        "identical_initialized_words": len(image),
        "uninitialized_padding_first": 1088,
        "uninitialized_padding_last": 2047,
        "quartus_truncates_only_uninitialized_padding": True,
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("fit_project", type=Path)
    parser.add_argument("compile_log", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.fit_project, args.compile_log), indent=2))
