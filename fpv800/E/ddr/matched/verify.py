"""Replay accepted and corrupted LPC7 requests over an AXI scheduling model."""
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from stage import HERE, O, digest
F=O/"F"
sys.path[:0]=[str(F),str(F/'verify')]
import lpc7f
from check_last import require, validate, CODECS, FF

SHARED='--shared' in sys.argv
BUILD=HERE/'build'
if SHARED: BUILD=BUILD/'shared-H'
REPORT=HERE/'shared' if SHARED else HERE
REPORT.mkdir(exist_ok=True)
SIM=BUILD/'obj/Vprobe'
BASE=F/'verify/build/capture'
OUT=BUILD/'tested'
LOGICAL_CLOCK=250000000

def run(name,scenario,inject=False):
    case=BASE/scenario
    out=OUT/name
    source=json.loads((case/'run.json').read_text())
    pictures=source['pictures'][:(2 if inject=='prior' else 1)] if inject else source['pictures']
    reject=inject or scenario.startswith('reject-')
    args=[SIM]
    with tempfile.TemporaryDirectory(dir=OUT) as scratch:
        run_dir=Path(scratch)
        for j,p in enumerate(pictures):
            args.extend([case/f'{j}.tiled',run_dir/f'{j}.env',p['fid'],str(p['reset'])])
        env=os.environ.copy()
        env.pop('BAD_READBACK',None)
        env.pop('BAD_PRIOR',None)
        if inject:
            env['BAD_PRIOR' if inject=='prior' else 'BAD_READBACK']='1'
        proc=subprocess.run(args,capture_output=True,text=True,timeout=180,env=env)
        log=proc.stderr+proc.stdout
        (OUT/(name+'.log')).write_text(log)
        if reject:
            match=re.search(r'REJECT error_code=(\d+) generation=(\d+) first_payload=0 writes=(\d+)',log)
            require(proc.returncode==1 and match and 'status=81' in log,log)
            code,gen,partial=map(int,match.groups())
            require(gen==len(pictures)-1 and partial<=122880,log)
            require(not (run_dir/f'{gen}.env').exists(),'rejection left a result')
            if inject and inject!='prior': require(code==10,'readback error not detected')
            print(f'{name} rejected, code {code}, generation {gen}',flush=True)
            return dict(error_code=code,generation=gen,prefix_words=partial),[]
        require(proc.returncode==0,log)
        data=log.strip().splitlines()
        require(len(data)==len(pictures)*2,log)
        rows=[]; checks=[]; records=[]; payloads=[]
        for j,p in enumerate(pictures):
            fields={}
            for token,line in zip(['AXI','PASS'],data[2*j:2*j+2]):
                tag,fid,*rest=line.split()
                require(token==tag and int(fid,16)==int(p['fid'],0),'unexpected transfer')
                fields.update({k:int(v) for k,v in zip(rest[::2],rest[1::2])})
            fid=int(p['fid'],0)
            packet,check=lpc7f.parse_checked((run_dir/f'{j}.env').read_bytes(),fid)
            records.append(run_dir/f'{j}.env.last')
            checks.append(check)
            payloads.append(packet)
            old_packet,_=lpc7f.parse_checked((case/f'{j}.env').read_bytes(),fid)
            expected=(8160 if p['height']==360 else 15232)
            require(fields['verified']==fields['written']==expected,'wrong AXI volume')
            require(fields['prior']==(0 if p['key'] else expected),'wrong prior reads')
            require(fields['generation']==j+1,'bad generation')
            expected_ar=540 if p['height']==360 else 1008
            require(fields['prior_bursts']==(0 if p['key'] else expected_ar),'prior burst count')
            require(fields['write_bursts']==fields['verify_bursts']==fields['replies']==(expected+63)//64,'reply count')
            rows.append(dict(scenario=name,index=j,height=p['height'],key=p['key'],
                  packet_bytes=len(packet),packet_matches_F=int(packet==old_packet),
                  last_matches_F=int(digest(records[-1])==digest(case/f'{j}.env.last')),
                  last_check128=check,f_cycles=p['cycles'],tiled_sha256=digest(case/f'{j}.tiled'),
                  **fields))
        h=pictures[0]['height']
        obu=OUT/(name+'.obu')
        obu.write_bytes(b''.join(payloads))
        hashes=validate(obu,pictures[0]['width'],h,checks,reference=records)
        print(f"{name} PASS {len(rows)} pictures, {sum(r['packet_matches_F'] for r in rows)} packets equal to F",flush=True)
        return hashes,rows

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    cwd=BUILD if SHARED else HERE
    for where,name in [(BUILD/'rtl','sources'),(cwd,'monitor'),(cwd,'binary')]:
        subprocess.run(['sha256sum','--check','--quiet',BUILD/f'{name}.sha256'],cwd=where,check=True)
    source_hashes={n:d for d,n in map(str.split,(BUILD/'sources.sha256').read_text().splitlines())}
    for n,h in source_hashes.items():
        if n=='rtl.f': continue
        q=O/'H/build/staged/rtl'/n
        if q.exists(): require(digest(q)==h,'H does not match simulation '+n)
    rows=[]; positive={}; negative={}
    for name in ('360p30','480p30'):
        positive[name],data=run(name,name)
        rows.extend(data)
    for name in ('reject-cold-inter','reject-changed-size','reject-first-pad','reject-final-pad'):
        negative[name],_=run(name,'reject-early-pad' if name=='reject-first-pad' else name)
    negative['bad-readback'],_=run('bad-readback','360p30',True)
    if SHARED: negative['bad-prior'],_=run('bad-prior','360p30','prior')
    with (REPORT/'frames.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)
    receipt=dict(shared_edges=SHARED,axi_hz=250000000/3 if SHARED else 150000000,scope='Integrated LPC7 and AXI Verilator simulation, no physical DDR or board',
                 matched_F=json.loads((BUILD/'adapter.json').read_text())['matched_F'],simulator_sha256=digest(SIM),verilator_source_sha256=digest(BUILD/'sources.sha256'),
                 decoder_sha256=digest(FF),decoders=CODECS,positive=positive,negative=negative,
                 checked_pictures=len(rows),packet_match_count=sum(r['packet_matches_F'] for r in rows),
                 last_match_count=sum(r['last_matches_F'] for r in rows),frame_csv_sha256=digest(REPORT/'frames.csv'),
                 sources={n:d for d,n in map(str.split,(BUILD/'sources.sha256').read_text().splitlines())},
                 monitor={n:d for d,n in map(str.split,(BUILD/'monitor.sha256').read_text().splitlines())})
    (REPORT/'results.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print('PASS',len(rows),'pictures',len(negative),'rejections',flush=True)

if __name__=='__main__':
    main()
