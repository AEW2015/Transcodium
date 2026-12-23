"""Preliminary rates from complete hardware captures, without decoding or quality claims."""
import sys,statistics as s,csv,json
from pathlib import Path
R=Path(__file__).resolve().parents[2]
for group in sys.argv[1:]:
    for size in sorted((R/'evidence'/group).glob('*p30')):
        n=0;rates=[];services=[];delays=[];windows=[];cpu=[];keys=[]
        for trace in sorted(size.glob('[01]?/stream.csv')):
            meta=json.loads(trace.with_name('encode.json').read_text())
            rows=list(csv.DictReader(trace.open()))
            b=[int(v['bytes']) for v in rows]
            services.extend(float(r['ready_ms']) for r in rows)
            complete=end=0
            for tick,row in enumerate(rows):
                # 1/3 ns units give exact 30 Hz intervals and 800 kb/s byte times.
                origin=tick*100_000_000
                complete=max(complete,origin)+3*(int(row['done_ns'])-int(row['start_ns']))
                end=max(complete,end)+int(row['bytes'])*30_000
                delays.append((end-origin)/3_000_000)
            cpu.extend(int(r['cpu_ns'])/1e6 for r in rows)
            assert len(b)==meta['timeline']==len(meta['source_frames'])
            n+=len(b)
            rates.append(.24*sum(b)/len(b))
            windows.extend(sum(b[j:j+30]) for j in range(len(b)-29))
            keys.extend(v for v in rows if int(v['key']))
        if not n:continue
        print(size.parent.name,size.name,len(rates),n,round(s.mean(rates),3),len(windows),sum(v>100000 for v in windows),max(windows),round(s.quantiles(services,n=100)[94],3),round(s.mean(cpu),3),len(keys),'link_p95',round(s.quantiles(delays,n=100)[94],3),'late',sum(d>50 for d in delays))
