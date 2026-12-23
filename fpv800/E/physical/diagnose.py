#!/usr/bin/env python3
"""Summarize failing endpoint rows, independently of any signoff decision."""
import argparse,json,re
from collections import Counter,defaultdict
from pathlib import Path
from report import STAGES,sha,single,normalized

def group(pin):
    if pin.startswith('u_lpddr4_mc/'):
        prefix='u_lpddr4_mc/lscc_lpddr4_mc_inst/'
        key=pin.removeprefix(prefix)
        if key.startswith(('u_lp4mem/','AXI_BI.','i_apb_cdc/')):return '/'.join(key.split('/')[:3])
        return 'controller/'+key.split('/')[0].split('[')[0][:48]
    if pin.startswith('application/wide.fast.engine/'):
        key=pin.split('application/wide.fast.engine/')[1]
        if key.startswith('encode/'):return '/'.join(key.split('/')[:3])
        return 'dma/'+key.split('/')[0].split('[')[0]
    if pin.startswith('application/'):return '/'.join(pin.split('/')[:2]).split('[')[0]
    return 'wrapper/'+pin.split('/')[0].split('[')[0]


def failures(section):
    table=re.split(r'^\d+\.\d+\s+Endpoint slacks\s*$',section,flags=re.M)[1]
    table,detail=re.split(r'^\d+\.\d+\s+Detailed Report\s*$',table,flags=re.M)
    pending=[]
    rows=[]
    groups=defaultdict(list)
    for line in table.splitlines():
        if '/' in line:pending.extend(p for p in re.split(r'[\s{}]+',line.split('|',1)[0]) if '/' in p)
        m=re.search(r'\|\s*(-?[0-9.]+) ns\s*$',line)
        if not m:continue
        if float(m[1])<0:
            rows.append(dict(slack_ns=float(m[1]),pins=pending))
            groups[group(pending[0])].append(rows[-1])
        pending=[]
    paths=[]
    for block in re.split(r'^\+{4} Path \d+ .+?$',detail,flags=re.M)[1:]:
        data={m[1].strip():m[2].strip() for m in re.finditer(r'^([A-Za-z ]+?):\s*([^\n]+)$',block.split('Source Clock Path')[0],re.M)}
        if 'Path Slack' not in data or '(Failed)' not in data['Path Slack']:continue
        paths.append(data)
    summary={k:dict(rows=len(v),worst=v[0],summed_slack_ns=round(sum(r['slack_ns'] for r in v),4))
             for k,v in groups.items()}
    clocks=Counter((r.get('Source Clock','?'),r.get('Destination Clock','?')) for r in paths)
    return dict(failing_rows=len(rows),worst=(rows or [None])[0],groups=summary,
                failing_detailed_clocks={f'{s} -> {d}':count for (s,d),count in clocks.items()},
                detailed_examples=paths[:8])


def diagnose(folder):
    path=folder/'routed.twr'
    text=path.read_text()
    marks=list(re.finditer(r'^\d+\s+(Setup|Hold) at Speed Grade (\S+) Corner at (-?\d+) Degrees\s*$',text,re.M))
    if len(marks)!=3:raise ValueError('three timing corners missing')
    output={'twr_sha256':sha(path),'route':str(folder.resolve()),'corners':{},
            'timing_summary':[normalized(s) for s in text.splitlines() if 'Timing Errors:' in s or 'MPW Errors' in s]}
    for i,name in enumerate(STAGES):
        section=text[marks[i].end():marks[i+1].start() if i<2 else None]
        output['corners'][name]=failures(section)
    return output


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('route',type=Path)
    print(json.dumps(diagnose(p.parse_args().route),indent=2))
