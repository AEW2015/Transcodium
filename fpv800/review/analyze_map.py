#!/usr/bin/env python3
"""Compare mapped hierarchy and revised clock sensitivity with the Transcodium Z shell."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

import audit


def one(folder):
    default = audit.HERE.parent.parent / "rtl"
    summary = audit.map_info(folder, json.loads((audit.HERE/"control.json").read_text()))
    orphans = []
    clocks = {}
    src = folder/"inputs"
    files = (src/"sources.f").read_text().splitlines()
    for name in files:
        if name in ("pcie_ep.sv", "pll_250.sv"):
            continue
        path = src/name
        if (default/name).is_file() and audit.sha(path) == audit.sha(default/name):
            continue
        rtl = re.sub(r"/\*.*?\*/|//[^\n]*", "", path.read_text(), flags=re.S)
        clocks[name] = dict(Counter(re.findall(r"\b(?:negedge|posedge)\s+\w+", rtl)))
        if set(clocks[name])-{"posedge clk"}:
            orphans.append(name)
    if orphans or any(name in files for name in ("scale720.sv", "pilot_scaler.sv")):
        raise ValueError("New clocks or scaler input found")
    if any(name not in files for name in ("dma_bench_wide.sv", "lpc7_encode.sv", "result_cdc.sv", "stream_cdc.sv")):
        raise ValueError("Missing DMA shell files")
    build = (folder/"build.log").read_text()
    dropped = re.findall(r"Total number of constraints dropped:\s*(\d+)", build)
    if len(dropped) < 2 or any(int(x) for x in dropped):
        raise ValueError("Missing or dropped map constraints")
    attrib = re.findall(r"Attribute 'async_reg' on Instance '(\S+)' in Module '(\S+)'", build)
    expect = {"lpc7_encode": {"error_meta", "error_flag"}}
    for module, n in [("stream_cdc_128s_2s_3s_6", 3), ("stream_cdc_33s_10s_11s_1536", 11),
                      ("result_cdc_65s_5s_6s_48", 6)]:
        expect[module] = {f"{rw}_{stage}[{i}]" for rw in ("read", "write")
                          for stage in ("sync", "meta") for i in range(n)}
        expect[module] |= {f"{side}_{state}[{i}]" for side in ("source", "sink")
                           for state in ("seen", "release") for i in range(2)}
    matched = {}
    for module, names in expect.items():
        observed = {name.replace("_reg", "") for name, group in attrib if group == module}
        if names != observed:
            raise ValueError(f"Unaccounted for early-stage synchronizer names in {module} {names^observed}")
        matched[module] = len(names)
    hrr = folder/audit.DB.parent/"dual_impl_map.hrr"
    sections = {}
    for part in hrr.read_text().split("Report for cell ")[1:]:
        path = re.search(r"Instance path:\s+(\S+)", part)[1]
        sections[path] = {k:float(n) for k, n in re.findall(
            r"^\s*(LUT4|EBR|LRAM|LUTRAM|PFUREG|MULT18|ACC54)\s+([.\d]+)\s+", part, re.M)}
    base = "bridge_top_x4/application/wide.fast.engine/encode/"
    cells = {name:sections[base+name] for name in ("descriptor", "pixels", "results", "pilot", "upper_queue", "encoders")}
    if cells["descriptor"]["LUTRAM"] != 102 or cells["pixels"]["EBR"] != 2 or cells["results"]["LUTRAM"] != 204:
        raise ValueError("Active cross-domain memory structure changed")
    return dict(map_sha256=summary["map_udb_sha256"], hrr_sha256=audit.sha(hrr),
                dropped_each_stage=[int(x) for x in dropped], changed_rtl_clock_edges=clocks,
                active_crossing_register_names_seen_in_ignored_attributes=matched, modules=cells,
                unused_split_writer=sections[base.rsplit("/encode/",1)[0]+"/pilot_writer"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("maps", type=Path, nargs="+")
    args = parser.parse_args()
    print(json.dumps({str(p):one(p) for p in args.maps}, indent=2))
