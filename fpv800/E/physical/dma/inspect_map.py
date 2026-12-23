"""Compare actual Synplify statistics FIFO inference in original and candidate maps."""
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import re
from stage import BASE,CDC,DMA,digest

EXPECTED='084ebf610f0fa24210d7cada876a2ab5f125fc37070b5757dfa7c3c548a0282b'

def inspect(folder):
    folder=Path(folder)
    src=folder/'inputs'
    h=digest((src/DMA).read_bytes())
    if h not in (BASE,EXPECTED):raise ValueError('unexpected DMA source')
    if digest((src/'result_cdc.sv').read_bytes())!=CDC:raise ValueError('unexpected result FIFO')
    vm=folder/'certuspro-nx/impl/dual_impl.vm'
    netlist=vm.read_text()
    names=re.findall(r'^  (\w+) ddr_stats \(',netlist,re.M)
    if len(names)!=1: raise ValueError(f'expected one stats instance {names}')
    start=netlist.index('module '+names[0]+' (')
    piece=netlist[start:netlist.index('endmodule',start)]
    counts=Counter(re.findall(r'\b(DPR16X4|PDP16K|DP16K|FD1P3\w+)\s+',piece))
    ffs={}
    for key,region in [('bar_match_q',netlist),('ddr_latched',netlist),('ddr_sent',netlist),('sink_data',piece)]:
        ffs[key]=len(set(re.findall(r'\bFD1P3\w+\s+\\'+key+r'(?:_reg)?\[(\d+)\]',region)))
    result=dict(path=str(folder),dma_sha256=h,stats_module=names[0],
                primitives=dict(counts),register_counts=ffs,vm_sha256=digest(netlist.encode()))
    return result

if __name__=='__main__':
    p=ArgumentParser(description=__doc__)
    p.add_argument('map',nargs='+')
    args=p.parse_args()
    data=[inspect(folder) for folder in args.map]
    print(json.dumps(data,indent=2))
