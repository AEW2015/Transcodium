#!/usr/bin/env python3
"""Independent comparison of uncovered physical paths to an explicit x32 inventory.

python3 -B E/physical/cdc/coverage.py --map G/build/map2 G/build/route7
Repeat with --map H/build/map H/build/route7. No timing or I/O signoff.
"""
from pathlib import Path
from collections import Counter
import argparse
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from report import physical_terms,normalized,sha,ROOT,DB
from audit import inspect
from stage import require,IP,TEST
from cdc import phy,check


def review(mapped,route):
    cfg=inspect(mapped/'inputs')
    vm=mapped/DB.parent/'dual_impl.vm'
    require(sha(route/DB)==sha(mapped/DB),'Map provenance mismatch')
    proof=phy.evidence(vm.read_text(),mapped/'inputs',IP,TEST)
    baseline=Counter(physical_terms(json.loads((ROOT/'review/control.json').read_text())['uncovered_connections']))
    lines=[normalized(row) for row in (route/'uncoveredConn.log').read_text().splitlines() if row.strip()]
    compare=phy.compare(baseline,Counter(physical_terms(lines)),proof['reset_path'])
    return dict(scope='Uncovered terminal inventory only. No STA or hardware acceptance.',
                status='DIFFERENT' if compare['added'] or compare['missing'] else 'MATCH',
                map=str(mapped),route=str(route),map_udb_sha256=sha(mapped/DB),netlist_sha256=sha(vm),
                manifest_sha256=cfg['manifest_sha256'],report_sha256=sha(route/'uncoveredConn.log'),
                lines=len(lines),b_cdc_pins=check.registers((route/'cdcRegisters.log').read_text(),cfg['release_cdc']),
                evidence=proof,**compare)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--map',dest='mapped',required=True,type=Path)
    parser.add_argument('route',type=Path)
    args=parser.parse_args()
    result=review(args.mapped.resolve(),args.route.resolve())
    print(json.dumps(result,indent=2))
    sys.exit(int(result['status']!='MATCH'))
