#!/usr/bin/env python3
"""Confirm physical realization of the map5 telemetry change.

python3 -B E/physical/cdc/stats.py K/build/map5 H/build/map5
This inspects synthesis output only. No timing or throughput conclusions.
"""
from pathlib import Path
import argparse
import json
import re
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cdc import check
from report import DB,sha,require


def review(folder):
    require(check.inputs(folder/'inputs')==check.APB,'Dedicated APB required')
    require(sha(folder/'inputs/dma_bench_wide.sv')==check.DMA,'Reviewed DMA variant required')
    source=folder/DB.parent/'dual_impl.vm'
    vm=source.read_text()
    module=check.unique(r'^  (\w+) ddr_stats \(',vm)
    fifo=check.module(vm,module)
    rams=re.findall(r'  DPR16X4 (\w+) \(\n([^;]+)\n\);',fifo)
    require(len(rams)==64,'Statistics distributed RAM count')
    bits=[]
    for _,body in rams:
        first,last=map(int,check.unique(r'\.DO\(data\[(\d+):(\d+)\]\)',body))
        require(first-last==3 and f'.DI(ddr_sent[{first}:{last}])' in body and '.WCK(codec_clk)' in body,
                'Statistics distributed RAM interface')
        bits.extend(range(last,first+1))
    require(sorted(bits)==list(range(256)),'Statistics bit coverage')
    outputs=re.findall(r'  FD1P3IX \\sink_data\[(\d+)\] +\(\n([^;]+)\n\);',fifo)
    require(sorted(int(i) for i,_ in outputs)==list(range(256)),'Statistics output register width')
    for i,body in outputs:
        require(f'.D(data[{i}])' in body and '.CK(clk)' in body and f'.Q(stats_out[{i}])' in body,
                'Statistics output register wiring')
    selects=re.findall(r'  FD1P3IX \\bar_match_q_reg\[(\d+)\] +\(\n([^;]+)\n\);',vm)
    require(sorted(int(i) for i,_ in selects)==list(range(21)),'Predecoded BAR entries')
    require(all('.CK(clk)' in body for _,body in selects),'BAR register clock')
    return dict(path=str(source),sha256=sha(source),module=module,
                distributed_ram_count=len(rams),registered_data_bits=len(outputs),bar_decode_registers=len(selects),
                scope='Synplify primitive pins only')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('map',type=Path,nargs='+')
    print(json.dumps([review(folder) for folder in parser.parse_args().map],indent=2))
