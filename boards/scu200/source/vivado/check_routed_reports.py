from pathlib import Path
import re
import sys

reports = Path(sys.argv[1])
timing = (reports / "timing.rpt").read_text()
summary = re.search(r"^\s*WNS\(ns\).*WPWS\(ns\).*\n[\s-]+\n([^\n]+)", timing, re.M)
if summary is None:
    raise SystemExit("No timing summary")
fields = summary[1].split()
if len(fields) != 12:
    raise SystemExit(f"Unexpected timing summary: {fields}")
for name, offset in (("setup", 0), ("hold", 4), ("pulse", 8)):
    slack, failed = float(fields[offset]), int(fields[offset + 2])
    if slack < 0 or failed:
        raise SystemExit(f"{name} timing failed with {slack:.3f} ns slack and {failed} endpoints")
    print(f"{name}_slack_ns={slack:.3f} {name}_failures={failed}")

route = (reports / "route_status.rpt").read_text()
def count(label):
    match = re.search(re.escape(label) + r"\.*\s*:\s*(\d+)\s*:", route)
    if not match:
        raise SystemExit(f"Missing route count for {label}")
    return int(match[1])

route_errors = count("nets with routing errors")
if route_errors or count("of routable nets") != count("of fully routed nets"):
    raise SystemExit("Incomplete physical routing")
print(f"route_errors={route_errors}")

skew = (reports / "bus_skew.rpt").read_text()
slacks = [
    float(slack) for slack in re.findall(r"^\s*(?:Slow|Fast)\s+-?\d+\.\d+\s+-?\d+\.\d+\s+(-?\d+\.\d+)\s*$", skew, re.M)
]
if not slacks or min(slacks) < 0:
    raise SystemExit("Bus skew missing or failed")
print(f"bus_skew_min_slack_ns={min(slacks):.3f}")

drc = (reports / "drc.rpt").read_text()
if re.search(r"^\|[^|]+\|\s*(?:Critical Warning|Error)\s*\|", drc, re.M):
    raise SystemExit("DRC reported a critical warning or error")
print("SCU200_ROUTED_REPORTS_PASS")
