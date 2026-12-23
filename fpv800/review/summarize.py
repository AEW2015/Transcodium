#!/usr/bin/env python3
"""Collect independent per-seed timing and active FIFO inventories in this directory."""
import json
from pathlib import Path
import subprocess
import sys

from audit import HERE,sha

SEEDS={
    "A5": ("A","route","map"),
    "A8": ("A","route8","map"),
    "B5": ("B","route2","map2"),
    "B8": ("B","route2-s8","map2"),
}


def run(key):
    arch,route,mapping=SEEDS[key]
    build=HERE.parent/arch/"build"
    folder=build/route
    twr=folder/"routed.twr"
    if not twr.is_file() or not (folder/"timing.log").is_file():
        print(key,"Awaiting timing reports")
        return
    cmd=[sys.executable,"-B",str(HERE/"audit.py"),str(folder),"--map",str(build/mapping)]
    full=(folder/"routed.bit").is_file()
    if not full:
        cmd.append("--before-drc")
    report=json.loads(subprocess.run(cmd,stdout=subprocess.PIPE,check=False).stdout)
    out=HERE/("route-"+key+".json")
    out.write_text(json.dumps(report,indent=2)+"\n")
    print(key,report["scope"],report["status"],report["issues"])
    if "route" not in report:
        return
    info=report["route"]
    print("   coverage",info["constraint_coverage_pct"],"%",info["connections"]["covered"],"of",info["connections"]["counted"])
    print("   worst ns",{k:r["worst"]["slack_ns"] for k,r in info["corners"].items()})
    if min(r["rows"] for r in info["corners"].values())<100:
        print("   Expanded endpoint inventory unavailable")
        return
    target=HERE/("endpoints-"+key+".json")
    pins=json.loads(target.read_text()) if target.is_file() else {}
    if pins.get("sha256")!=info["hashes"]["routed.twr"] or pins.get("check_sha256")!=sha(HERE/"endpoints.py"):
        pins=json.loads(subprocess.check_output([sys.executable,"-B",str(HERE/"endpoints.py"),str(twr)]))
        assert pins["sha256"]==info["hashes"]["routed.twr"]
        target.write_text(json.dumps(pins,indent=2)+"\n")
    for corner,value in pins["corners"].items():
        print("  ",corner, "control omissions",value["unlisted_control_pins"],"reset omissions",value["unlisted_reset_pins"],"payload changes",
              value["payload_counts_differing_from_r16z_s5"],"minimum listed slack ns",
              min(g["min_ns"] for g in value["groups"].values()))


if __name__=="__main__":
    for key in (sys.argv[1:] or SEEDS):
        run(key)
