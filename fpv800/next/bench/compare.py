"""Attribute release timing separately from packet quality using the measured per-picture timestamps."""
from shared import *
from duel import report as rep
from statistics import mean
from bisect import bisect_right
from pathlib import Path
import re
rep.OUT=OUT
def contrast(items):
    durations={k:[] for k in ('available','one','fragment','observed')}
    rawpeak=cappedpeak=changed=waited=0
    for directory in items:
        records=list(csv.DictReader((directory/'stream.csv').open()))
        sizes=[];tails=[];made=[]
        link=dict.fromkeys(durations,0)
        for x in records:
            raw=int(x['produced_ns'])
            output=int(x['done_ns'])
            anchor=int(x['scheduled_ns'])
            size=int(x['bytes'])
            rawpeak=max(rawpeak,size+sum(sizes[bisect_right(made,raw-10**9):]))
            cappedpeak=max(cappedpeak,size+sum(sizes[bisect_right(tails,output-10**9):]))
            prefix=min(size,100000-sum(sizes[bisect_right(tails,raw-10**9):]))
            assert 0<=prefix<=size
            changed+=int(0<prefix<size)
            waited+=int(output-raw>100000)
            for label,head,first,last in [('available',0,raw,raw),('one',0,output,output),
                     ('fragment',prefix,raw,output),('observed',int(x.get('head_bytes',0)),int(x.get('first_ns',raw)),output)]:
                start=link[label]
                if head:start=max(start,first)+head*10000
                end=max(start,last)+(size-head)*10000 if size>head else start
                link[label]=end
                durations[label].append((end-anchor)/1e6)
            sizes.append(size);tails.append(output);made.append(raw)
        assert len(records)==len(made)
    assert cappedpeak<=100000
    result=dict(pictures=len(durations['observed']),raw_peak=rawpeak,cap_peak=cappedpeak,possible_splits=changed,waits_over_100us=waited)
    for key,values in durations.items():
        result[key+'_late']=sum(v>50 for v in values)
        result[key+'_p95_ms']=rep.p95(values)
    return result
def timing(stem,exps):
    rows=[]
    for exp in exps:
        items=sorted((N/'records').glob(exp+'-*-full/*/*'))
        assert [p.name for p in items]==list(PICS)
        for group,d in [('suite',items),('flight',items[:2])]:
            expected=sum(read(m/'score.json')['d50_late'] for m in d)
            info=contrast(d)
            assert info['observed_late']==expected,(exp,group,expected,info['observed_late'])
            rows.append(dict(experiment=exp,scope=group,**info))
    rep.write(stem,rows)
    return rows
def signoff():
    rows=[]
    for a in 'FH':
        for d in sorted((ROOT/a/'build').iterdir()):
            if not re.fullmatch(r'((mix|bar|fine|deep)[bm]?[0-9]+|mixref)',d.name):continue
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
if __name__=='__main__':
    if len(sys.argv)>1:
        for r in timing('release',sys.argv[1:]):print(r['experiment'],r['scope'],r['observed_late'],r['fragment_late'])
    for r in signoff():print(r['arch'],r['run'],r['status'],r.get('setup_hot_ns'))
