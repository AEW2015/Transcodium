from results import report as rep
from shared import *
import re
def lineage(d,item,report):
    key=re.fullmatch(r'(stretch|finer)([a-z]*)([0-9]+)',d.name)
    family,variant,seed=key.groups()
    assert item['seed']==int(seed)
    db='certuspro-nx/impl/dual_impl_map.udb'
    original=d.parent/('map_'+family)/db
    assert digest(original)==digest(d/db)
    assert 'Setup at Speed Grade 9_High-Performance_1.0V' in report
    def sdc(raw):
        section=raw.split('\n1.1  SDC Constraints')[1].split('\n1.2  Constraint Coverage')[0]
        commands=[x for x in section.splitlines() if re.match('^(create|set)_[a-z_]+ ',x.strip())]
        assert commands
        return sha256(section.encode()).hexdigest(),len(commands)
    item['sdc_sha256'],item['commands']=sdc(report)
    item.update(map_db=digest(original),routed_db=digest(d/'routed.udb'))
    if (d/'placed.udb').exists():
        parent=d.parent/(family+seed)
        assert variant=='p' and digest(d/'placed.udb')==digest(parent/'routed.udb')
        assert digest(parent/db)==item['map_db']
        assert 'Performance Grade:   8_High-Performance_1.0V' in (d/'par.log').read_text()
        assert sdc(report)==sdc((parent/'routed.twr').read_text())
        item.update(placement=parent.name,placed_db=digest(d/'placed.udb'))
    else:item['placement']='fresh'
def signoff():
    rows=[]
    for a in 'FH':
        for d in sorted((ROOT/a/'build').iterdir()):
            if not re.fullmatch(r'(stretch|finer|spatial|stride)[a-z]*[0-9]+',d.name):continue
            item=dict(arch=a,run=d.name,seed=int((d/'seed').read_text()))
            if any(d.glob('superseded-by-*.log')):item['status']='Superseded'
            elif not (d/'routed.twr').exists():item['status']='No timing report'
            else:
                s=(d/'routed.twr').read_text()
                lineage(d,item,s)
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
