"""Check both DDR PHY-to-user inventories and the two Trial 111 capture sites."""
import argparse
from collections import defaultdict
import csv
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from stage_beta import READ_RETURN


CORNERS = {f"{speed} 900mV {temp}C Model" for speed in ("Fast", "Slow") for temp in (0, 100)}
PHASES = {bank+"-"+phase for bank in ("a", "b") for phase in ("0", "1", "l_0", "l_1")}
SOURCE = ("ddr|bank_a_emif|bank_b_emif|arch|arch_inst|io_tiles_wrap_inst|io_tiles_inst|"
          "tile_gen[0].lane_gen[3].lane_inst~phy_reg1")
PENDING = "ddr|scratch|b_launch|write_pending"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_related(run):
    """Require one worst path per capture per group and consistent sites across all panels."""
    tsv, log = run/"related/transfers.tsv", run/"related.log"
    raw = log.read_text()
    require("Quartus Prime Timing Analyzer was successful. 0 errors" in raw, "STA did not complete")
    panels = {}
    for line in raw.splitlines():
        if not line.startswith("RELATED "):
            continue
        corner, group, kind, count, minimum, failures = line[8:].rsplit(" ",5)
        key = (corner, group, kind)
        require(corner in CORNERS and kind in {"setup","hold"} and key not in panels, "bad panel")
        panels[key] = (int(count), Decimal(minimum), int(failures))
    sites = {}
    fanout_sites = {}
    paths = defaultdict(dict)
    watched = {name: [] for name in READ_RETURN}
    failures = []
    with tsv.open() as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            corner, group, kind = key = tuple(row[k] for k in ("corner","group","check"))
            node, site = row["capture"],row["capture_site"]
            slack = Decimal(row["slack_ns"])
            require(slack.is_finite() and node and site and key in panels, "invalid transfer")
            require(node not in paths[key], "duplicate transfer")
            paths[key][node] = slack
            require(sites.setdefault(node,site)==site, "inconsistent capture site")
            if group.startswith("out-"):
                origin=group[4:]
                require(row["source"]==origin and row["source_site"].startswith("FF_X"),
                        "unexpected launch register")
                require(fanout_sites.setdefault(origin,row["source_site"])==row["source_site"],
                        "launch location changed")
            if slack < 0:
                failures.append(row)
            if group == "a-l_1" and node in watched:
                require(row["source"]==SOURCE and row["source_site"]=="IO12LANE_X78_Y87_N0",
                        "Bank A lane mapping changed")
                watched[node].append((corner, kind, slack))
    reference = ("Slow 900mV 100C Model","launch-in","setup")
    launch = set(paths[reference])
    require(PENDING in launch and all(node.startswith(PENDING) for node in launch), "launch register")
    require(fanout_sites=={node:sites[node] for node in launch} and
            len(set(fanout_sites.values()))==len(launch),"launch sites or fanout missing")
    groups = PHASES | {"launch-in"} | {"out-"+node for node in launch}
    require(set(panels)=={(c,g,k) for c in CORNERS for g in groups for k in ("setup","hold")},
            "panel inventory")
    stable = {}
    for key, summary in panels.items():
        c,g,k = key
        targets = paths[key]
        require(stable.setdefault(g,set(targets))==set(targets), "changed transfer endpoints")
        require((len(targets), min(targets.values(),default=Decimal("Infinity")),
                 sum(x<0 for x in targets.values()))==summary, "transfer summary mismatch")
        if g not in {"a-1","b-1"}:
            require(targets, "empty transfer group")
    captures = {}
    for node, rows in watched.items():
        require(len(rows)==8, "missing Bank A transfer")
        captures[node] = dict(site=sites[node], requested=READ_RETURN[node],
            **{k+"_ns":str(min(s for c,kind,s in rows if k==kind)) for k in ("setup","hold")})
    return dict(transfers_sha256=digest(tsv),log_sha256=digest(log),panels=len(panels),
                counts={g:len(nodes) for g,nodes in sorted(stable.items())},
                captures=captures, failures=failures,
                sites_match=all(sites[name]==site for name,site in READ_RETURN.items()),
                launch_inventory=sorted(launch), launch_sites=fanout_sites, qualified=False)


def check_pinned(receipt):
    require(not receipt["failures"] and receipt["sites_match"], "DDR transfer slack or site")
    require(receipt["launch_inventory"] in ([PENDING],[PENDING,PENDING+"~DUPLICATE"]),
            "Bank B launch mapping requires review")
    require(all(Decimal(v["hold_ns"])>0 for v in receipt["captures"].values()), "no hold margin")
    return receipt


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("report",type=Path)
    args=parser.parse_args()
    evidence=inspect_related(args.run)
    with args.report.open("x") as out:
        json.dump(evidence,out,indent=2)
    print("Read return",evidence["captures"],"Failures",len(evidence["failures"]))
    check_pinned(evidence)
