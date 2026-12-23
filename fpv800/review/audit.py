#!/usr/bin/env python3
"""Offline LFCPNX-100 map and route checks. Never touches a device.

Checks inherited clocks and uncovered connections explicitly. Parses named
FIFO synchronizer timing when the expanded endpoint report is available.
The resulting inventory is a timing review aid, not full CDC verification.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
DB = Path("certuspro-nx/impl/dual_impl_map.udb")
CORNERS = (("Setup", "9_High-Performance_1.0V", "100"),
           ("Setup", "9_High-Performance_1.0V", "-40"), ("Hold", "m", "-40"))
STAGES = ("setup_hot", "setup_cold", "hold_cold")


def sha(path):
    with path.open("rb") as f:
        h = sha256()
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
        return h.hexdigest()


def single(pattern, text):
    values = re.findall(pattern, text, re.M)
    if len(values) != 1:
        raise ValueError(f"Found {len(values)} entries for {pattern}")
    return values[0]


def normalized(text):
    # Generated IP instance numbering moves with hierarchy and packing.
    text = re.sub(r"secured_signal_\d+_(933|934)\b", r"secured_signal_IDX_\1", text)
    text = re.sub(r"secured_instance_\d+_([023])/", r"secured_instance_IDX_\1/", text)
    return " ".join(text.split())


# The same two async reset pins can be packed in a single Radiant row
# or reported separately. Match only the complete archived row and counts.
RESET_PINS = tuple(f"application/reset250_reg[{i}].ff_inst/LSR" for i in (0, 1))
RESET_PAIR = "{" + " ".join(RESET_PINS) + "}"
RESET_NET = "Net application.reset_n_i *term* "
LED_DEST = " *term* application/endpoint/lscc_pcie_x4_inst_link0_dl_link_up_o_RNINTOBA/C not covered"


def split_reset_report(reference):
    return (reference.replace("Listing 2 End Points", "Listing 3 End Points")
            .replace(RESET_PAIR, " | No arrival time ".join(RESET_PINS))
            .replace("poin | ts | 2 |", "poin | ts | 3 |"))


def physical_terms(lines):
    """Normalize two known packing aliases, preserving pin multiplicity."""
    out = []
    for row in lines:
        if row == RESET_NET + RESET_PAIR + " not covered":
            out.extend(RESET_NET + pin + " not covered" for pin in RESET_PINS)
        elif row == "Net application.endpoint.transaction_up" + LED_DEST:
            # bridge_top.sv ties endpoint.link0_tl_link_up_o to transaction_up.
            # This alias is accepted solely on the unchanged LED cone's C input.
            out.append("Net application.transaction_up" + LED_DEST)
        else:
            out.append(row)
    return sorted(out)


def sections(report):
    sdc = report.split("\n1.1  SDC Constraints\n")[1].split("Operating conditions:")[0]
    rows = [normalized(line) for line in sdc.splitlines() if line.strip().startswith(("set_", "create_"))]
    unconstrained = report.split("\n1.4  Unconstrained Report\n")[1].split("\n1.5  Combinational Loop\n")[0]
    return sorted(rows), normalized(unconstrained)


def device(text):
    cfg = {}
    for field in ("Design", "Family", "Device", "Package", "Performance"):
        cfg[field] = single("^" + field + r"(?: Grade)?:\s+(\S+)\s*$", text[:1000])
    expected = dict(Design="bridge_top_x4", Family="LFCPNX", Device="LFCPNX-100",
                    Package="LFG672", Performance="9_High-Performance_1.0V")
    if cfg != expected:
        raise ValueError(f"Unexpected design or speed {cfg}")
    return cfg


def map_info(folder, control):
    contents = (folder / "inputs.sha256").read_text().splitlines()
    files = {}
    for row in contents:
        digest, name = row.split(maxsplit=1)
        if name in files or Path(name).is_absolute() or ".." in Path(name).parts or sha(folder / name) != digest:
            raise ValueError(f"Invalid map manifest or digest mismatch for {name}")
        files[name] = digest
    changes = [name for name, expected in control["inherited"].items() if files.get("inputs/" + name) != expected]
    if changes:
        raise ValueError(f"Modified board or crossing inputs require review {changes}")
    dma = (folder/"inputs/dma_bench_wide.sv").read_bytes()
    if dma.count(b"!write_large && !pilot_meta && !split;") != 1 or sha256(
        dma.replace(b"!write_large && !pilot_meta && !split;", b"!write_large;")
    ).hexdigest() != control["r16z_dma"]:
        raise ValueError("DMA differs from reviewed unsplit LPC7 adaptation")
    build = (folder / "build.log").read_text()
    if "MAP_PASS certuspro-nx" not in build.splitlines():
        raise ValueError("Map completion missing")
    mrp = folder / DB.parent / "dual_impl.mrp"
    text = mrp.read_text()
    dev = device(text)
    resources = {}
    for field in ("SLICE registers", "LUT4s", "Block RAMs", "Large RAMs", "Multipliers (18x18)", "ACC54"):
        name = re.escape(field).replace(r"\ ", r"\s+")
        used, capacity = single(r"^\s*Number of " + name + r":\s+([.\d]+) out of\s+(\d+)", text[:10000])
        resources[field] = dict(used=json.loads(used), capacity=int(capacity))
        if float(used) > int(capacity):
            raise ValueError(f"Resource excess in {field}")
    return dict(path=str(folder.resolve()), device=dev, resources=resources, input_files=len(files),
                manifest_sha256=sha(folder / "inputs.sha256"), map_udb_sha256=sha(folder/DB),
                mrp_sha256=sha(mrp), reviewed_board_inputs=sorted(control["inherited"]),
                dma_change="unsplit only", ignored_async_reg=build.count("Attribute 'async_reg'"))


def unpack(body):
    # Radiant can combine several endpoint pins into a single timing row.
    expected = int(single(r"Listing\s+(\d+)\s+End Points", body))
    pending, count, smallest, pins = [], 0, None, {}
    for line in body.splitlines():
        if "/" in line:
            pending.extend(pin for pin in re.split(r"[\s{}]+", line.split("|", 1)[0]) if "/" in pin)
        match = re.search(r"\|\s*(-?[0-9.]+) ns\s*$", line)
        if match:
            if not pending:
                raise ValueError("Missing endpoint name in slack table")
            slack = float(match[1])
            count += 1
            if smallest is None or slack < smallest["slack_ns"]:
                smallest = dict(slack_ns=slack, pins=pending.copy())
            for pin in pending:
                if "/encode/" in pin:
                    pins[pin] = min(pins.get(pin, slack), slack)
            pending.clear()
    if count != expected or not count or pending:
        raise ValueError(f"Incomplete endpoint table {count} of {expected}")
    return count, smallest, pins


def expected_pins(hold):
    """Path-only constraints time setup into first stages. Hold applies locally."""
    for fifo, width in (("descriptor", 3), ("pixels", 11), ("results", 6)):
        for side in ("write", "read"):
            for i in range(width):
                if not hold:
                    yield f"{fifo}/{side}_meta[{i}]"
                yield f"{fifo}/{side}_sync[{i}]"
        for side in ("source", "sink"):
            yield f"{fifo}/{side}_release[1]"
            if not hold:
                yield f"{fifo}/{side}_seen[0]"
            yield f"{fifo}/{side}_seen[1]"
    if not hold:
        yield "error_meta"
    yield "error_flag"
    yield "encoder_reset[1]"


def endpoint_info(section, stage):
    body = re.split(r"^\d+\.\d+\s+Endpoint slacks\s*$", section, flags=re.M)[1]
    body = re.split(r"^\d+\.\d+\s+Detailed Report\s*$", body, flags=re.M)[0]
    count, worst, pins = unpack(body)
    expected = set(expected_pins(stage == "hold_cold"))
    observed = {}
    for pin, slack in pins.items():
        if not pin.endswith(".ff_inst/DF"):
            continue
        label = pin.split("/encode/")[1].split(".ff_inst/DF")[0].replace("_reg", "")
        if label in expected:
            observed[label] = slack
    detail = dict(rows=count, worst=worst, expected_control_pins=len(expected),
                  listed_control_pins=len(observed), worst_control_slack_ns=min(observed.values(), default=None))
    if count > 100 and expected-set(observed):
        detail["missing_control_pins"] = sorted(expected-set(observed))
    if stage != "hold_cold":
        for net in ("dma_clk", "codec_clk"):
            period, target, actual, freq = single(
                rf"^ From {net}\s+\|\s+Target\s+\|\s+([.\d]+) ns\s+\|\s+([.\d]+) MHz\s+"
                r"\| Actual \(all paths\) \|\s+([.\d]+) ns\s+\|\s+([.\d]+) MHz", section)
            detail[net] = dict(period_ns=float(period), target_MHz=float(target),
                               reported_path_period_ns=float(actual), reported_frequency_MHz=float(freq))
    return detail


def timing(text, control, issues):
    dev = device(text)
    rows, uncovered = sections(text)
    if rows != control["sdc"]:
        issues.append("SDC clocks or exceptions differ from R7S8")
    reference = control["unconstrained"]
    same_pins = uncovered in (reference, split_reset_report(reference))
    if not same_pins:
        issues.append("Unconstrained start/end point or port differs from R7S8")
    if not re.search(r"1\.5  Combinational Loop\s+=+\s+None\b", text):
        issues.append("Loop report requires review")
    if re.search(r"\b[1-9]\d*\s+MPW Errors?", text):
        issues.append("Minimum pulse width violation")
    coverage = float(single(r"^Constraint Coverage:\s+([\d.]+)%\s*$", text))
    reports = re.findall(
        r"^\s*(Setup|Hold) at Speed Grade (\S+) Corner at (-?\d+) Degrees\s+"
        r"Timing Errors:\s+(\d+) endpoints;\s+Total Negative Slack:\s+(-?[.\d]+) ns", text, re.M)
    marks = list(re.finditer(r"^\d+\s+(Setup|Hold) at Speed Grade (\S+) Corner at (-?\d+) Degrees\s*$", text, re.M))
    if tuple(row[:3] for row in reports) != CORNERS or tuple(m.groups() for m in marks) != CORNERS:
        raise ValueError("Three expected corners missing or misordered")
    results = {}
    for i, stage in enumerate(STAGES):
        err, tns = reports[i][3:]
        section = text[marks[i].end():marks[i+1].start() if i < 2 else None]
        record = endpoint_info(section, stage)
        record.update(errors=int(err), tns_ns=float(tns))
        if int(err) or float(tns) or record["worst"]["slack_ns"] < 0:
            issues.append(f"Timing failed for {stage}")
        if record.get("missing_control_pins"):
            issues.append(f"Expanded {stage} report omitted named control endpoints")
        results[stage] = record
    return dict(device=dev, constraint_coverage_pct=coverage, same_sdc=rows == control["sdc"],
                same_unconstrained=same_pins, same_unconstrained_grouping=uncovered == reference,
                reported_unconstrained_end_rows=int(single(r"Listing (\d+) End Points", uncovered)),
                corners=results)


def dump_info(folder, log, coverage, control, issues):
    ignored, counted, covered = [int(x) for x in single(
        r"Connections ignored\s+(\d+)\s+counted\s+(\d+)\s+covered\s+(\d+)", log)]
    lines = [normalized(x) for x in (folder/"uncoveredConn.log").read_text().splitlines() if x.strip()]
    terms = physical_terms(lines)
    if counted-covered != len(lines) or terms != physical_terms(control["uncovered_connections"]):
        issues.append("Uncovered physical terminals differ from R16Z or report counts disagree")
    if abs(covered/counted*100-coverage) > .000101:
        issues.append("Timing coverage disagrees with connection counts")
    arcs = Counter()
    for raw in (folder/"cdcRegisters.log").read_text().splitlines():
        if not raw.strip():
            continue
        row = re.fullmatch(r"(\S+)\s+(\S+)\s+from\s+(\S+)\s+to\s+(\S+)", raw.strip())
        if not row:
            raise ValueError(f"Unrecognized CDC registry entry {raw}")
        _, _, src, dst = row.groups()
        arcs[f"{src} -> {dst}"] += 1
    if not arcs["dma_clk -> codec_clk"] or not arcs["codec_clk -> dma_clk"]:
        issues.append("Bidirectional DMA/codec registry missing")
    return dict(counted=counted, ignored=ignored, covered=covered, uncovered=lines,
                reported_uncovered_rows=len(lines), uncovered_physical_terminals=len(terms),
                reset_pair_grouped=any(RESET_PAIR in row for row in lines),
                registry_pin_counts=dict(arcs), cdc_sha256=sha(folder/"cdcRegisters.log"),
                uncovered_sha256=sha(folder/"uncoveredConn.log"))


def route_info(folder, mapping, control, issues, before_drc=False):
    data = dict(path=str(folder.resolve()))
    if sha(folder/DB) != mapping["map_udb_sha256"]:
        issues.append("Route map UDB differs from supplied map")
    par = (folder/"par.log").read_text()
    for name in ("Number of errors", "Number of unrouted conns"):
        if single(r"^PAR_SUMMARY::" + name + r" = (\d+)\s*$", par) != "0":
            issues.append(name + " nonzero")
    if single(r"Total number of constraints dropped:\s*(\d+)", par) != "0":
        issues.append("Dropped constraints")
    if single(r"^PAR_SUMMARY::Run status = (\S+)", par) != "Completed":
        issues.append("PAR incomplete")
    reports = ["par.log", "routed.udb", "routed.twr", "timing.log", "uncoveredConn.log", "cdcRegisters.log"]
    data.update(timing((folder/"routed.twr").read_text(), control, issues))
    data["connections"] = dump_info(folder, (folder/"timing.log").read_text(),
                                     data["constraint_coverage_pct"], control, issues)
    if not before_drc:
        reports.extend(["drc.log", "bitgen.log", "routed.bit"])
        if "drc returned with no errors or warnings" not in (folder/"drc.log").read_text():
            issues.append("DRC did not pass cleanly")
        if "Bitstream generation complete!" not in (folder/"bitgen.log").read_text():
            issues.append("Bitgen incomplete")
    for name in reports:
        if not (folder/name).stat().st_size:
            issues.append("Empty " + name)
    data["hashes"] = {name:sha(folder/name) for name in reports}
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("route", nargs="?", type=Path)
    p.add_argument("--map", type=Path, help="default sibling map")
    p.add_argument("--before-drc", action="store_true", help="timing stage only")
    a = p.parse_args()
    if not a.route and not a.map:
        p.error("supply ROUTE or --map MAP")
    control = json.loads((HERE/"control.json").read_text())
    issues = []
    result = dict(scope="map" if not a.route else "through STA" if a.before_drc else "through bitgen",
                  check_sha256=sha(Path(__file__)), control_sha256=sha(HERE/"control.json"), issues=issues)
    try:
        result["map"] = map_info(a.map or a.route.parent/"map", control)
        if a.route:
            result["route"] = route_info(a.route, result["map"], control, issues, a.before_drc)
    except (OSError, ValueError, IndexError, KeyError, ZeroDivisionError) as exc:
        issues.append(str(exc))
    result["status"] = "FAIL_OR_INCOMPLETE" if issues else "PASS_IN_SCOPE"
    result["limitation"] = "No route-specific per-arc settling, metastability, protocol or hardware qualification"
    print(json.dumps(result, indent=2))
    return int(bool(issues))


if __name__ == "__main__":
    sys.exit(main())
