#!/usr/bin/env python3
"""Check Radiant PAR and three-corner static timing before invoking DRC."""
import re
import sys
from pathlib import Path


def check(directory):
    par = (directory / "par.log").read_text()
    timing = (directory / "routed.twr").read_text()
    for label, pattern in (
        ("unrouted connections", r"^PAR_SUMMARY::Number of unrouted conns = (\d+)\s*$"),
        ("dropped constraints", r"Total number of constraints dropped:\s*(\d+)"),
    ):
        if re.findall(pattern, par, flags=re.M) != ["0"]:
            raise ValueError(f"missing, ambiguous or nonzero count of {label}")
    corners = re.findall(
        r"^\s*(Setup|Hold) at Speed Grade (\S+) Corner at (-?\d+) Degrees\s+"
        r"Timing Errors:\s+(\d+) endpoints;\s+Total Negative Slack:\s+(-?[.\d]+) ns",
        timing, flags=re.M)
    if [c[:3] for c in corners] != [
        ("Setup", "9_High-Performance_1.0V", "100"),
        ("Setup", "9_High-Performance_1.0V", "-40"),
        ("Hold", "m", "-40"),
    ]:
        raise ValueError("missing or unexpected timing corners")
    for mode, _, temp, errors, slack in corners:
        print(f"{mode} {temp} C, {errors} failing endpoints, TNS {slack} ns")
    if any(int(e) or float(s) != 0 for _, _, _, e, s in corners):
        raise ValueError("setup or hold timing failed")
    if re.search(r"\b[1-9]\d*\s+MPW Errors?", timing):
        raise ValueError("minimum pulse width violation")
    coverage = re.findall(r"^Constraint Coverage:\s+([\d.]+)%\s*$", timing, re.M)
    if len(coverage) != 1 or float(coverage[0]) < 99.9962:
        raise ValueError("missing or reduced timing coverage")
    if not re.search(r"1\.5  Combinational Loop\s+=+\s+None\b", timing):
        raise ValueError("combinational-loop report requires review")
    print(f"Constraint coverage {coverage[0]}%. Review uncovered points and clock crossings manually.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 fpga/check_timing.py ROUTE_DIRECTORY")
    try:
        check(Path(sys.argv[1]))
    except (ValueError, OSError) as exc:
        sys.exit(f"Timing check failed: {exc}")
