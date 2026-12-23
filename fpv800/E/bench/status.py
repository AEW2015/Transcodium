from pathlib import Path
import time,json,subprocess
from datetime import datetime,timezone
root=Path(__file__).resolve().parents[2]
print(datetime.now(timezone.utc).isoformat(timespec='seconds'))
mem={x.split()[0][:-1]:int(x.split()[1])/1048576 for x in Path('/proc/meminfo').read_text().splitlines()}
print('GiB available, free swap',round(mem['MemAvailable'],2),round(mem['SwapFree'],2),Path('/proc/pressure/memory').read_text().splitlines()[-1][:17])
for a in 'EFGHJK':
    p=root/a/'build'
    for d in sorted(p.glob('map*')):
        if not d.is_dir() or not (d/'build.log').is_file():continue
        content=(d/'build.log').read_text(errors='ignore')[-2000:]
        result='mapped' if 'MAP_PASS' in content else 'failed' if 'failed: child' in content else content.strip().splitlines()[-1][:28]
        if result.startswith('##'):
            f=d/'certuspro-nx/impl/synlog/dual_impl_fpga_mapper.srr'
            if f.exists():result=f.read_text(errors='ignore').strip().splitlines()[-1][:52]
        if result!='mapped':print(a,d.name,result)
    for d in sorted(p.glob('route*')):
        if not (d/'par.log').exists():continue
        if (d/'route.status').exists():
            status=(d/'route.status').read_text().strip()
            if status=='0':
                import re
                status='errors '+','.join(re.findall('Timing Errors: (\\d+) endpoints',(d/'routed.twr').read_text()))
            print(a,d.name,status);continue
        text=(d/'par.log').read_text()
        print(a,d.name,round((time.time()-(d/'seed').stat().st_mtime)/60,1),'min',text.strip().splitlines()[-1][:50])
for d in (root/'evidence').glob('rtl*'):
    if d.is_dir():print(d.name,len(list(d.glob('*/*/encode.json'))),len(list(d.glob('*/*/tmp*/*.env'))))
