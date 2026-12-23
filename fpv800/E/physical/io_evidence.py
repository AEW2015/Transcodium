#!/usr/bin/env python3
"""Read the generated constraints, actual BB port sets and PAD reports."""
from pathlib import Path
import argparse
from collections import Counter
import json
import re
from audit import inspect
from pads import verify
from stage import ROOT,IP,TEST,digest,require


def summarize(folder,route):
    cfg=json.loads((IP/'lpddr4_mc.cfg').read_text())
    tester=TEST/'ip/lpddr4_mc/lpddr4_mc.cfg'
    test_cfg=json.loads(tester.read_text())
    for k in ('MC_CA_DRV','MC_DQ_DRV','MC_ODT_VAL','CA_ODT_VAL','DQ_ODT_VAL','SOC_ODT_VAL',
              'DQ_SLEW_RATE','DQS_SLEW_RATE','CK_SLEW_RATE','CA_SLEW_RATE','DDR_CMD_FREQ'):
        require(cfg[k]==test_cfg[k],k)
    inputs=inspect(folder/'inputs')
    vm=folder/'certuspro-nx/impl/dual_impl.vm'
    netlist=vm.read_text()
    cells=re.findall(r'^\s*BB\s+\\(DQ|DQS|DMI)\[(\d+)\]\.u_\w+_BB\s+\((.*?)\n\);',netlist,re.S|re.M)
    seen=set()
    portsets=Counter()
    for kind,num,body in cells:
        label=f'ddr_{kind.lower()}_io[{num}]'
        names=sorted(re.findall(r'\.(\w+)\(',body))
        require('.B('+label+')' in body,'BB port mapping '+label)
        require(label not in seen,'duplicate '+label)
        seen.add(label)
        portsets[','.join(names)]+=1
    require(seen=={p for p in inputs['ddr_pins'] if p.startswith(('ddr_dq','ddr_dmi'))},'missing BB instances')
    guide=next((TEST/'vendor_docs/text').glob('FPGA-IPUG-02127-2.2*'))
    history=TEST/'lesson_10/lesson_10_axi_clock_sweep.md'
    result=dict(map=str(folder),controller_settings=cfg,settings_match_tester=True,
                inputs_sha256=inputs['manifest_sha256'],complete_pdc_io=inputs['complete_pdc_io'],
                bb_primitive_pin_sets=portsets,bb_instances=len(seen),
                source_hashes={str(p):digest(p) for p in (vm,guide,tester,history,
                               TEST/'scripts/create_project.tcl',IP/'constraints/lpddr4_mc.ldc')},
                limits='Synthesis exposes the digital buffer connections. No direct electrical, dynamic impedance or hardware measurement.')
    if route is not None:
        issues=[]
        pad=route/'routed.pad'
        rows=verify(pad,issues,inputs['complete_pdc_io'])
        result.update(route=str(route),pad_sha256=digest(pad),pad_issues=issues,
                      measured_from_pad={k:len(v) for k,v in rows['data_attributes'].items()},
                      ddr_count=len(rows['ports']),pairs=len(rows['pairs']),pcie_count=rows['pcie_ports'])
    return result


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--map',type=Path,required=True)
    ap.add_argument('route',type=Path,nargs='?')
    a=ap.parse_args()
    print(json.dumps(summarize(a.map.resolve(),a.route.resolve() if a.route else None),indent=2))
