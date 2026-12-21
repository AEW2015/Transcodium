#!/usr/bin/env python3
"""Stage Bank A write-credit and PCIe result-count cuts on the q118 coordinate deck."""

from argparse import ArgumentParser
import json
from pathlib import Path

from replay_wide_av1_transport import replace
from stage_p1_wide_av1 import canonical, paired_sources, sha, write_profile


PARENT = "d7a3a319a665d4f9bf14e1f5b7f32efe126174db406b7f2fbcf1c3e0e969a9eb"
DMA = "prepared/native_dma"
C2H = f"{DMA}/hawkeye_dma_c2h.sv"
ARBITER = f"{DMA}/hawkeye_dma_bank_arbiter.sv"
PINS = {C2H: "a212ebe33e98d1700f9931eae2eb1d715b89aa5e183b5a94d477b3453ce0ecb9",
        ARBITER: "c3a12c3d34d52bb0e36dd19022343ffeec7bbca4988ad47cf8fe11bbae80e1b5"}


def retime_c2h(source):
    source = replace(source, "    logic [31:0] left, marker;",
                     "    logic [17:0] left;\n    logic [31:0] marker;")
    source = replace(source, "    wire [5:0] chunk_bytes = left < 32 ? left[5:0] : 6'd32;",
                     "    wire [5:0] chunk_bytes = left < 18'd32 ? left[5:0] : 6'd32;")
    source = replace(source, "    wire last_chunk = left == {26'd0, chunk_bytes};",
                     "    wire last_chunk = left <= 18'd32;")
    source = replace(source, "                        left <= lease_length;",
                     "                        left <= lease_length[17:0];")
    return replace(source, "                            left <= left - {26'd0, chunk_bytes};", """                            // The 32-bit lease is range-checked before READ. Each
                            // nonterminal packet consumes exactly one aligned beat.
                            left <= last_chunk ? 18'd0 : {left[17:5] - 13'd1, left[4:0]};""")


def retime_write_credit(source):
    return replace(source,
                   "        assign write_room[client] = write_count[client] != WRITE_COUNT'(WRITE_DEPTH) || dequeue_write;",
                   """        // At full occupancy, wait for the B response to update the count.
        // Keep B routing and upstream readiness out of the AW/W grant path.
        assign write_room[client] = write_count[client] != WRITE_COUNT'(WRITE_DEPTH);""")


def stage(control, output):
    parent, preparation, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    source_identity = profile["source_identity"]
    if parent != PARENT or profile["base_id"] != parent or sha(canonical(source_identity)) != parent:
        raise ValueError("expected the verified q118 coordinate deck")
    for name, pinned in profile["preparation_sha256"].items():
        if sha((control / name / "preparation.json").read_bytes()) != pinned:
            raise ValueError(f"the parent {name} preparation differs")
    sources = {name: (control / "fit-project" / name).read_bytes() for name in PINS}
    if {name: sha(data) for name, data in sources.items()} != PINS:
        raise ValueError("the active P1 transport sources differ")
    rtl = {C2H: retime_c2h(sources[C2H].decode()).encode(),
           ARBITER: retime_write_credit(sources[ARBITER].decode()).encode()}
    host_root = control / "linux-module"
    host = {name: (host_root / name).read_bytes() for name in source_identity["linux_source_sha256"]}
    if {name: sha(data) for name, data in host.items()} != source_identity["linux_source_sha256"]:
        raise ValueError("the P1 Linux source differs")
    spec = source_identity["firmware"]
    firmware = (host_root / spec["name"]).read_bytes()
    if sha(firmware) != spec["sha256"] or len(firmware) != spec["bytes"]:
        raise ValueError("the P1 firmware differs")
    identity = {**source_identity, "parent": parent, "scope": "P1 q118 coordinate and transport timing cuts",
                "rtl_changes_sha256": {**source_identity["rtl_changes_sha256"],
                                       **{name: sha(data) for name, data in rtl.items()}}}
    return write_profile(control, output, preparation, verify, identity, rtl, host, firmware)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("q118_coordinate_profile", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("the output directory must be new")
    print(stage(args.q118_coordinate_profile.resolve(), args.output.resolve())["base_id"])


if __name__ == "__main__":
    main()
