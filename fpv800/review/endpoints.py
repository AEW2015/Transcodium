#!/usr/bin/env python3
"""Summarize active asynchronous FIFO pins in expanded Radiant endpoint reports.

Cross-check names and RAM packing against the R16Z-S5 ledger. These are
minimum reported per-pin slacks, not a per-arc timing or MTBF analysis.
"""
from collections import Counter, defaultdict
import argparse
import json
from pathlib import Path
import re

import audit

# R16Z-S5 endpoint ledger. Descriptor uses 64 frame ID bits + two flags.
# 65 x 32 result FIFO uses two banks of distributed RAM.
BASELINE={
    "descriptor.ramw_inst.WD": 66, "descriptor.ramw_inst.WAD": 34,
    "results.ramw_inst.WD": 130, "results.ramw_inst.WAD": 136,
    "pixels.PDP16K_MODE_inst.DI": 33, "pixels.PDP16K_MODE_inst.ADW": 20,
    "pixels.PDP16K_MODE_inst.ADR": 20, "pixels.PDP16K_MODE_inst.CEW": 2,
    "pixels.PDP16K_MODE_inst.CER": 2,
    "descriptor.sink_data.DF": 66, "results.sink_data.DF": 65,
}


def summarize(corner,section):
    body=re.split(r"^\d+\.\d+\s+Detailed Report\s*$",section,flags=re.M)[0]
    n,worst,pins=audit.unpack(body)
    if n<=100:
        raise ValueError("Need timing -endpoints 100000 or equivalent expanded report")
    hold=corner=="hold_cold"
    controls=set(audit.expected_pins(hold))
    dma_sides={"descriptor":"source","pixels":"source","results":"sink"}
    resets={f"{fifo}/{side}_release[{i}]" for fifo,local in dma_sides.items()
            for side in ("source","sink") if not hold or side==local for i in (0,1)}
    if not hold:
        resets.update(("encoder_reset[0]","encoder_reset[1]"))
    found=set()
    table=defaultdict(dict)
    for pin,slack in pins.items():
        if pin.endswith(".ff_inst/LSR"):
            label=pin.split("/encode/")[1].split(".ff_inst/LSR")[0].replace("_reg","")
            if label in resets:
                table["control.reset_LSR"][label]=slack
        if pin.endswith(".ff_inst/DF"):
            label=pin.split("/encode/")[1].split(".ff_inst/DF")[0].replace("_reg","")
            if label in controls:
                found.add(label)
                stage="crossing" if ("_meta" in label or "_seen[0]" in label) else "local"
                table["control."+stage][label]=slack
        if m:=re.search(r"/encode/(descriptor|pixels|results)/data\w*\.(\w+)/(\w+)$",pin):
            group=".".join((m[1],m[2],re.sub(r"\d+$","",m[3])))
            table[group][pin]=slack
        if m:=re.search(r"/encode/(descriptor|results|pixels)/sink_data[^./]*\.ff_inst/DF$",pin):
            table[m[1]+".sink_data.DF"][pin]=slack
    groups={}
    for name,p in sorted(table.items()):
        groups[name]=dict(count=len(p),min_ns=min(p.values()),worst=min(p,key=p.get))
    changes={k:len(v) for k,v in table.items() if not k.startswith("control.") and len(v)!=BASELINE.get(k)}
    changes.update({k:0 for k in BASELINE.keys()-table.keys()})
    return dict(endpoint_rows=n,unlisted_control_pins=sorted(controls-found),
                unlisted_reset_pins=sorted(resets-table["control.reset_LSR"].keys()),
                payload_counts_differing_from_r16z_s5=changes,groups=groups)


def registry(path):
    counts=defaultdict(Counter)
    extras=[]
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        reg,pin,_,s,_,d=line.split()
        branch=reg.split(".encode.")[-1].split(".")[0] if ".encode." in reg else "top"
        if branch not in {"descriptor","pixels","results","pilot","error_meta_reg"}:
            extras.append(line)
        counts[branch][s+" to "+d]+=1
    return dict(branch_counts=counts,other_pins=extras)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report",type=Path)
    args=parser.parse_args()
    report=args.report
    cdc=report.with_name("cdcRegisters.log")
    text=report.read_text()
    sections=re.split(r"^\d+\.\d+\s+Endpoint slacks\s*$", text, flags=re.M)[1:]
    data={corner:summarize(corner,section) for corner,section in zip(audit.STAGES,sections,strict=True)}
    print(json.dumps(dict(report=str(report),sha256=audit.sha(report),check_sha256=audit.sha(Path(__file__)),registry=registry(cdc),corners=data),indent=2))


if __name__=="__main__":
    main()
