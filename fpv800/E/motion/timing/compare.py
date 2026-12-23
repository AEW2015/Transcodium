"""Summarize expanded Radiant endpoint coverage for the existing routes."""
import csv
from pathlib import Path
import re

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
MATCHES={
    'results_ce':r'/encode/results/(sink_data|read_gray|read_ptr).*ff_inst/CE',
    'encoder_reset_lsr':r'/encode/encoder_reset.*ff_inst/LSR',
    'pixel_full_df':r'/encode/pixels/pixel_write.full_q.*ff_inst/DF',
    'packet_left_df':r'/packet_left.*ff_inst/DF',
    'errors_df':r'/errors.*ff_inst/DF',
    'cmd_addr8_df':r'/encode/encoders/memory/cache/cmd_addr\[8\]\.ff_inst/DF',
}
def corner(p):
    state=''; vals={}
    with p.open() as f:
        for s in f:
            if not state:
                m=re.match(r'^\d+  (Setup|Hold) at Speed Grade .+ Corner at (-?\d+) Degrees\s*$',s)
                if m: state='_'.join(m.groups())
                continue
            if not re.match(r'^\d+\.\d+\s+Endpoint slacks\s*$',s):continue
            failures=0;count=0
            values={'wns':None,**{k:None for k in MATCHES}}
            name=''
            for ln in f:
                if '  Detailed Report' in ln: break
                if '/' in ln:name=ln
                if not name or ' ns' not in ln:continue
                slack=float(ln.split('|')[-1].split()[0])
                count+=1
                if slack<0:failures+=1
                if values['wns'] is None: values['wns']=slack
                if '/encode/' in name or 'packet_left' in name or '/errors' in name:
                    for key,pattern in MATCHES.items():
                        if values[key] is None and re.search(pattern,name): values[key]=slack
                name=''
            if count<1000: raise ValueError(f'incomplete {p}')
            vals[state]={'architecture':p.parents[2].name,'route':p.parent.name,
                         'corner':state,'listed':count,'negative':failures,**values}
            state=''
    if len(vals)!=3:raise ValueError(f'incomplete corners {p}')
    yield from vals.values()

if __name__=='__main__':
    rows=[r for c in 'CDEF' for p in sorted((ROOT/c/'build').glob('route*/routed.twr')) for r in corner(p)]
    with (HERE/'placements.csv').open('w') as out:
        writer=csv.DictWriter(out,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
