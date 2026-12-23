"""Read only native synthesis, placement, STA and volatile session evidence."""
import sys,re,hashlib,json,csv
from pathlib import Path
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root))
from review.audit import unpack,STAGES
out=root/'E/results'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write(name,rows):
    (out/f'{name}.json').write_text(json.dumps(rows,indent=1)+'\n')
    if rows:
        with (out/f'{name}.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for d in rows for k in d)))
            w.writeheader();w.writerows(rows)
def inspect(a,mapname=None):
    m=root/a/'build'/(mapname or ('map2' if a=='G' else 'map'))
    f=m/'certuspro-nx/impl/dual_impl.mrp'
    if not f.exists():return []
    text=f.read_text()[:11500]
    value=dict(arch=a,store='LPDDR4' if a in 'GHK' else 'On chip',search='nine' if a in 'FH' else 'center')
    for name,field in [('LUT4','LUT4s'),('FF','SLICE registers'),('EBR','Block RAMs'),('LRAM','Large RAMs'),('MULT9','MULT9'),('ACC54','ACC54')]:
        match=re.search(r'Number of '+field.replace(' ',r'\s+')+r':\s+(\d+) out of\s+(\d+)',text)
        value[name]=int(match[1])
    value.update(map_manifest=sha(m/'inputs.sha256'),map_report=sha(f))
    rows=[]
    for d in sorted(m.parent.glob('route*')):
        if not (d/'par.log').is_file():continue
        if sha(d/'certuspro-nx/impl/dual_impl_map.udb')!=sha(m/'certuspro-nx/impl/dual_impl_map.udb'):
            if a in 'HK':continue
            raise AssertionError(d)
        value['map']=m.name
        log=(d/'par.log').read_text()
        row=dict(value,seed=int((d/'seed').read_text()),directory=str(d.relative_to(root)),stage='Routing')
        slices=re.findall(r'^\s*SLICE\s+(\d+)/39936',log,re.M)
        if slices:row['slices']=int(slices[-1])
        if (d/'retired.txt').exists():row['stage']='Superseded after pads' 
        if (d/'route.status').exists() and not (d/'retired.txt').exists():
            if (d/'route.status').read_text().strip()!='0':row['stage']='Route failed'
            else:
                twr=(d/'routed.twr').read_text()
                sections=re.split(r'^\d+\.\d+\s+Endpoint slacks\s*$',twr,flags=re.M)
                results=re.findall(r'Timing Errors:\s+(\d+) endpoints',twr)
                assert len(results)==3 and len(sections)>=4
                row.update(violations=sum(map(int,results)),timing_sha256=sha(d/'routed.twr'),mpw_errors=sum(map(int,re.findall(r'(\d+)\s+MPW Errors?',twr))))
                for name,section in zip(STAGES,sections[1:]):
                    body=re.split(r'^\d+\.\d+\s+Detailed Report\s*$',section,flags=re.M)[0]
                    _,worst,_=unpack(body)
                    row[name+'_ns']=worst['slack_ns']
                    row[name+'_endpoint']=worst['pins'][0]
                row['stage']='Timing failed' if row['violations'] or row['mpw_errors'] else 'STA'
        if (d/'routed.bit').is_file():
            row.update(sha256=sha(d/'routed.bit'),stage='Bitstream')
        rows.append(row)
    return rows or [dict(value,stage='Mapped',map=m.name)]
records=[]
for a in 'DEFGHJK':
    if a=='H':records.extend(inspect('H','map'))
    records.extend(inspect(a,'map2' if a=='H' else None))
    for name in ['map3','map4','map5','map6']:
        if a in 'HK' and (root/a/'build'/name/'inputs.sha256').exists():
            if 'MAP_PASS' in (root/a/'build'/name/'build.log').read_text():records.extend(inspect(a,name))
hardware=[]
for session in sorted([p for tag in ('paired','cadence') for p in (root/'evidence').glob(f'session-{tag}*')]):
    a=session.name.split('-')[1][-1]
    if a not in 'DEFGHJK':continue
    if not (session/'trial-receipt.json').exists():continue
    r=json.loads((session/'trial-receipt.json').read_text())
    for row in records:
        if row.get('sha256')==r['sha256']:row['stage']='SRAM tested'
    back=session/'rollback-receipt.json'
    rollback=json.loads(back.read_text()) if back.exists() else {}
    hardware.append(dict(arch=a,folder=str(session.relative_to(root)),image=r['sha256'],load_verified=r['load_verified'],flash_programmed=r['flash_programmed'],
                        restored=rollback.get('load_verified') and not rollback.get('flash_programmed'),restored_image=rollback.get('sha256')))
write('implementation',records);write('sessions',hardware)
for r in records:
    print(r['arch'],r.get('seed'),r['stage'],r.get('violations'),*(r.get(n+'_ns') for n in STAGES))
