#!/usr/bin/env python3
"""Check an SCU200 Vivado hierarchy against the plan budgets and SU65P."""
import argparse
import hashlib
import json
from pathlib import Path
import re

# Total LUTs, 36 Kb-equivalent tiles, UltraRAM blocks and DSP slices.
CAPACITY = {
    "SU65P": (30000, 108, 0, 144),
    "AU15P": (77760, 144, 0, 576),
    "A200T": (134600, 365, 0, 740),
    "SU150P": (63000, 168, 16, 384),
    "A100T": (63400, 135, 0, 240),
    "SU100P": (46080, 144, 0, 144),
}
RESOURCES = ("lut", "bram36", "uram", "dsp")
SU65P_LIMITS = {**dict(zip(RESOURCES, CAPACITY["SU65P"])), "ff": 60000}
DEVICE = "xcsu200p-sbva1024-2-e"
TOP = "xilinx_pcie4_uscale_ep"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_hierarchy(report, *, device=DEVICE):
    data = report.read_text()
    def field(key):
        m = re.search(r"^\| " + key + r"\s*:\s*(.+)$", data, re.M)
        if not m:
            raise ValueError(f"Missing Vivado {key}")
        return m[1].strip()
    if field("Device") != device:
        raise ValueError(f"Expected {device} reports")
    rows, stack, columns = {}, [], []
    for line in data.splitlines():
        if not line.startswith("|") or not line.endswith("|"):
            continue
        parts = line[1:-1].split("|")
        if parts[0].strip() == "Instance":
            columns = [c.strip() for c in parts]
            continue
        if not columns or len(parts) != len(columns):
            continue
        col = dict(zip(columns, parts))
        name = parts[0].strip()
        if not name or name.startswith("("):
            continue
        depth = (len(parts[0])-len(parts[0].lstrip()))//2
        if depth > len(stack):
            raise ValueError("Malformed Vivado hierarchy indentation")
        stack[depth:] = [name]
        rows["/".join(stack)] = dict(lut=int(col["Total LUTs"]), ff=int(col["FFs"]),
            bram36=int(col["RAMB36"])+int(col["RAMB18"])/2,
            uram=int(col["URAM"]), dsp=int(col["DSP Blocks"]))
    top = field("Design")
    if not rows or list(rows)[0] != top:
        raise ValueError("Missing design total")
    return top, field("Design State"), rows


def margins(used):
    checks = {}
    for target, limits in CAPACITY.items():
        left = {k: n-used[k] for k, n in zip(RESOURCES, limits)}
        slack = limits[0]*85//100-used["lut"]
        fits = min(left.values()) >= 0
        checks[target] = dict(capacity_margin=left, lut_margin_85pct=slack,
                              capacity_fits=fits, planning_fits=fits and slack>=0)
        if target == "SU65P" and "ff" in used:
            left["ff"] = SU65P_LIMITS["ff"] - used["ff"]
            checks[target]["capacity_fits"] = min(left.values()) >= 0
            checks[target]["planning_fits"] = min(left.values()) >= 0 and slack >= 0
            checks[target]["percent_used"] = {
                key: round(100*used[key]/limit, 3) if limit else None
                for key,limit in SU65P_LIMITS.items()
            }
            checks[target]["all_within_85pct"] = all(
                100*used[key] <= 85*limit for key,limit in SU65P_LIMITS.items())
    return checks


def route_stats(folder):
    timing = (folder / "timing.rpt").read_text()
    m = re.search(r"^\s*WNS\(ns\).*?WHS\(ns\).*\n[- \t]+\n([^\n]+)", timing, re.M)
    if not m or len(m[1].split()) < 8:
        raise ValueError("Missing design timing summary")
    summary = m[1].split()
    setup, hold = float(summary[0]), float(summary[4])
    status = (folder / "route_status.rpt").read_text()
    def count(what):
        m = re.search(r"# of " + what + r"\.+\s*:\s*(\d+)\s*:", status)
        if not m:
            raise ValueError(f"Missing route count for {what}")
        return int(m[1])
    errors = count("nets with routing errors")
    complete = count("fully routed nets") == count("routable nets") > 0
    met = ("All user specified timing constraints are met." in timing and
           setup >= 0 and hold >= 0 and int(summary[2]) == int(summary[6]) == 0)
    return dict(setup_ns=setup, hold_ns=hold, routing_errors=errors, routed=complete,
                timing_met=met, passed=complete and not errors and met)


def measure(report, *, paired_stream=False):
    top, state, rows = parse_hierarchy(report)
    folder = report.parent
    result = dict(part=DEVICE, top=top, state=state, usage=rows[top],
                  hierarchy_sha256=digest(report))
    # Preserve hierarchy paths to avoid double-counting parents and children.
    picks = re.compile(r"/(imx477_live|receiver|debayer|axi_smc|user_application|requester|pair|encoder|anchor|cache|strips|"
                       r"scu200_pcie_i|codec_cdc|camera_raw_reader|lpddrmc_0|uhd_transcode|"
                       r"codec|windowed.memory|windows|worker|dct|contexts|coefficients|.*\.worker|.*\.syntax|entropy|"
                       r"writer|.*\.queue|.*\.cache|.*\.fwd|.*\.inv|.*\.dct|.*\.storage|"
                       r"tile_cache|tile_pool|pool|bank_[ab]|predictor|pattern|store|packet|reconstruct)$")
    result["modules"] = {k:v for k,v in rows.items() if picks.search(k)}
    if top == TOP:
        required = ["scu200_pcie_i", "user_application", "codec_cdc"]
        if paired_stream:
            # The diagnostic tap and reference cache must be in this image.
            required += ["imx477_live", "pair", "pair/encoder", "encoder/anchor/cache"]
            if any("lpddr" in name.lower() or "hyperram" in name.lower() for name in rows):
                raise ValueError("Unexpected external memory on paired stream")
        else:
            required += ["uhd_transcode", "lpddrmc_0"]
        if not all(any(k.endswith("/"+suffix) and v["lut"] for k,v in rows.items()) for suffix in required):
            raise ValueError("Incomplete shell, possibly unresolved IP")
        result["budgets"] = margins(rows[top])
    if state in ("Routed", "Physopt postRoute"):
        result["route"] = route_stats(folder)
        result["sha256"] = {name: digest(folder/name) for name in
            ("timing.rpt","route_status.rpt","codec_shell.pdi","codec_shell.ltx")
            if (folder/name).is_file()}
    return result


def passes_target(result, target):
    checks = result.get("budgets", {}).get(target, {})
    # Keep the original five-device LUT planning rule. The smaller SU65P
    # profile must meet the same percentage for every counted resource.
    gate = "all_within_85pct" if target == "SU65P" else "planning_fits"
    return result.get("route", {}).get("passed", False) and checks.get(gate, False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path, help="Vivado report_utilization -hierarchical")
    p.add_argument("--target", choices=CAPACITY, help="require timing, routing, capacity and 85%% LUTs (all resources for SU65P)")
    p.add_argument("--json", type=Path)
    p.add_argument("--paired-stream", action="store_true", help="check the cam6 streaming shell")
    args = p.parse_args()
    result = measure(args.report, paired_stream=args.paired_stream)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2)+"\n")
    print(result["top"], result["state"], result["usage"])
    if "route" in result:
        print(result["route"])
    if "budgets" in result:
        if args.target == "SU65P":
            detail = result["budgets"]["SU65P"]
            print("SU65P utilization (%)", detail["percent_used"],
                  "all resources within 85%", detail["all_within_85pct"])
        print("Target   LUT(85%)   LUT(max)   BRAM36   URAM    DSP    planning")
        for k,b in result["budgets"].items():
            m = b["capacity_margin"]
            print(f'{k:<8} {b["lut_margin_85pct"]:>8} {m["lut"]:>10} {m["bram36"]:>8} '
                  f'{m["uram"]:>6} {m["dsp"]:>6}    {"fits" if b["planning_fits"] else "over"}')
    if args.target and not passes_target(result, args.target):
        raise SystemExit("SCU200 proxy gate failed or incomplete")


if __name__ == "__main__":
    main()
