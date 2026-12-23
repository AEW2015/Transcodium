"""Read the Synplify .vm and report PCIELL TX_READY paths to queue controls."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from stage import BASE

UPDATED='0f3828088ecfc9c0bd2ae2994520e9de15540af0011514c55b350096f3e2c9e4'


def inspect(folder):
    source=sha256((folder/'inputs/bridge_top.sv').read_bytes()).hexdigest()
    if source not in (BASE,UPDATED):raise ValueError('Unexpected bridge revision')
    net=(folder/'certuspro-nx/impl/dual_impl.vm').read_text()
    name,=re.findall(r'^  (\w+) \\wide\.wide_transmit\s+\(',net,re.M)
    start=net.index('module '+name+' (')
    tx=net[start:net.index('endmodule',start)]
    if not re.search(r'^input native_tx_ready ;',tx,re.M):
        raise ValueError('Cannot locate endpoint ready port')
    comb={}
    flops={}
    for kind,cell,body in re.findall(r'^  (\w+) (\\?\S+)\s+\(\n([^;]+)\n\);',tx,re.M):
        ports=dict(re.findall(r'\.(\w+)\(([^)]+)\)',body))
        if kind.startswith('FD'):
            flops[cell.lstrip('\\')]=ports
        elif 'Z' in ports:
            dst=ports.pop('Z')
            comb[dst]=(kind,cell,list(ports.values()))
    def paths(wire):
        if wire=='native_tx_ready':return [[]]
        if wire not in comb:return []
        kind,cell,srcs=comb[wire]
        return [p+[(kind,cell)] for src in srcs for p in paths(src)]
    result={}
    occupied,=[r for r in ('ready_flags.occupied','ready_flags.tx_flags.occupied') if r in flops]
    for reg in (occupied,'ready_flags.full','read_slot_reg'):
        flop=flops[reg]
        chain,=paths(flop['D'])
        result[reg]=dict(ready_depth=len(chain),cells=chain,clock=flop['CK'],sync_clear=flop['CD'])
    return dict(map=str(folder),source=source,module=name,registers=result,
                all_one_lut=all(r['ready_depth']==1 for r in result.values()))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('maps',type=Path,nargs='+')
    print(json.dumps([inspect(p) for p in cli.parse_args().maps],indent=2))
