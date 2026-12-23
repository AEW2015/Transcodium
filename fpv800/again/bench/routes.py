from results import report as rep
from shared import *
import re
def signoff():
    rows=[]
    for a in 'FH':
        for d in sorted((ROOT/a/'build').iterdir()):
            if not re.fullmatch(r'(swift|view|ready|credit)[a-z]*[0-9]+',d.name):continue
            item=dict(arch=a,run=d.name,seed=int((d/'seed').read_text()))
            if any(d.glob('superseded-by-*.log')):item['status']='Superseded'
            elif not (d/'routed.twr').exists():item['status']='No timing report'
            else:
                s=(d/'routed.twr').read_text()
                errors=re.findall(r'Timing Errors: (\d+) endpoints',s)
                assert len(errors)==3
                stages=re.split(r'^\d+\.\d+\s+Endpoint slacks\s*$',s,flags=re.M)[1:]
                assert len(stages)==3
                for c,st,n in zip(['setup_hot','setup_cold','hold_cold'],stages,errors):
                    z=re.search(r'\|\s*([\-0-9.]+) ns\s*$',st.split('Detailed Report')[0],re.M)
                    assert z
                    item[c+'_ns']=float(z[1]);item[c+'_failures']=int(n)
                item['status']='Failed timing' if any(map(int,errors)) else 'Timing passed'
                if (d/'audit.json').is_file() and (d/'routed.bit').is_file():
                    assert not read(d/'audit.json')['issues'] and not any(map(int,errors))
                    item['status']='Signed off'
                    item['bitstream']=digest(d/'routed.bit')
                item['sta']=digest(d/'routed.twr')
            rows.append(item)
    rep.write('routes',rows)
    return rows

if __name__=="__main__":
    for r in signoff():print(r["arch"],r["run"],r["status"],r.get("setup_hot_ns"))
