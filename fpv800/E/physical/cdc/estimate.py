#!/usr/bin/env python3
"""Inspect dedicated-APB timing output without making a timing-closure claim.

python3 -B E/physical/cdc/estimate.py /path/to/estimate.twr
"""
from pathlib import Path
import argparse
import json
import re
import sys
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cdc import check
from report import STAGES,sha,sections,clocks,normalized
from diagnose import group


def inspect(path):
    text=path.read_text()
    sdc,_=sections(text)
    issues=[]
    summary=dict(twr=str(path),sha256=sha(path),scope='Clock and coverage diagnosis only. Not a timing signoff.',
                 release_check_issues=issues,summary=[normalized(s) for s in text.splitlines() if 'Timing Errors:' in s or 'MPW Errors' in s],
                 corners={})
    summary['reported_timing_errors']=[int(n) for n in re.findall(r'Timing Errors:\s+(\d+) endpoints',text)]
    summary['mpw_errors']=[int(n) for n in re.findall(r'(\d+)\s+MPW Errors',text)]
    summary['status']='TIMING_ERRORS' if any(summary['reported_timing_errors']+summary['mpw_errors']) else 'NO_ESTIMATED_ERRORS'
    try:summary['constraints']=check.sdc(sdc,True)
    except ValueError as exc:issues.append(str(exc))
    marks=list(re.finditer(r'^\d+\s+(Setup|Hold) at Speed Grade (\S+) Corner at (-?\d+) Degrees\s*$',text,re.M))
    if len(marks)!=3:raise ValueError('Missing corners')
    for i,name in enumerate(STAGES):
        section=text[marks[i].end():marks[i+1].start() if i<2 else None]
        corner=summary['corners'][name]={}
        if i<2:
            corner['clocks']=clocks(section,issues)
        try:corner['release']=check.endpoints(section,name,True)
        except ValueError as exc:issues.append(name+' '+str(exc))
        part=section.split('Endpoint slacks')[1].split('Detailed Report')[0]
        pending=[]
        stats={}
        for line in part.splitlines():
            if '/' in line:
                pending.extend(pin for pin in re.split(r'[\s{}]+',line.split('|',1)[0]) if '/' in pin)
            end=re.search(r'\|\s*(-?[0-9.]+) ns\s*$',line)
            if end and pending:
                val=float(end[1])
                if val<0:
                    category=group(pending[0])
                    label=category if category.startswith(('wrapper/','dma/','AXI_BI','i_apb_')) else category.split('/')[0]
                    entry=stats.setdefault(label,dict(count=0,worst_ns=val,first_failed=pending[0]))
                    entry['count']+=1
                pending=[]
        corner['failing_rows']=stats
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('twr',type=Path)
    print(json.dumps(inspect(p.parse_args().twr),indent=2))
