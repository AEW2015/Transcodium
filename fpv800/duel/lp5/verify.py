"""Check actual H transactions, timing events and independent AV1 reconstructions."""
import ast
from collections import Counter, deque
import csv
from decimal import Decimal
import json
import os
import subprocess
import sys
from stage import root, here, build, digest
sys.path[:0]=[str(root),str(root/'H/verify')]
from H import lpc7h as codec
from check_last import validate, CODECS

def require(cond, msg):
    if not cond: raise ValueError(msg)

def params():
    """Read the published constants, honoring the class inheritance chain."""
    names=('LPDDR5_5500_1x16_BG_BL32','LPDDR5_6400_1x16_BG_BL32','LPDDR5_6400_1x16_BG_BL16')
    values={}
    tree=ast.parse((here/'upstream/lpddr5.py').read_text())
    for i,name in enumerate(names):
        cls=next(t for t in tree.body if isinstance(t,ast.ClassDef) and t.name==name)
        if i: require(cls.bases[0].id==names[i-1],name)
        for a in cls.body:
            if isinstance(a,ast.Assign) and isinstance(a.value,ast.Constant):
                values[a.targets[0].id]=a.value.value
    def ck(k):
        t=values[k]
        ns=Decimal(t[:-2])*(1000 if t.endswith('us') else 1)
        return int((ns/Decimal('1.25')).to_integral_value(rounding='ROUND_CEILING'))
    keys='tCK tCL tBURST tCCD_L tRCD tRP tRAS tWR tRTP tWTR tWTR_L tRTW tRRD tXAW tPPD tREFI tRFC'.split()
    expected=(1,17,2,4,15,15,34,28,4,5,10,1,4,16,2,3120,168)
    require(tuple(map(ck,keys))==expected,values)
    require(values['tCK']=='1.25ns' and values['device_rowbuffer_size']=='2KiB' and
            (values['bank_groups_per_rank'],values['banks_per_rank'],values['device_bus_width'],values['burst_length'])==(4,16,16,16),values)
    return {k:values[k] for k in keys}

def audit(trace):
    """Re-run the timed trace, then check constraints on its command stream."""
    path=build/(trace.stem+'-events.csv')
    with path.open('wb') as out:
        subprocess.run([build/'replay',trace],stdout=out,check=True)
    with trace.open() as f: requests=list(csv.DictReader(f))
    addr_beats=((r,i,int(r['addr'],16)+32*i) for r in requests for i in range(int(r['beats'])))
    current={}; earliest={}; observed=Counter(); counts=Counter()
    t0=-100000; last_act=last_pre=last_cmd=t0; active=deque(maxlen=4)
    columns={}; global_gap=0; activating=None
    with path.open() as f:
        for e in csv.DictReader(f):
            t=int(e['ck']); b=int(e['bank']); row=int(e['row']); op=e['op']; group=b%4
            require(t>last_cmd and t>=global_gap,(e,last_cmd,global_gap))
            last_cmd=t
            if op!='REF':require(t<(counts['REF']+1)*3120,e)
            counts[op]+=1
            if op=='REF':
                require(t==counts['REF']*3120 and not current and t>=last_pre+15,e)
                global_gap=t+168
            elif op in ('PRE','PREA'):
                require(t>=last_pre+2 and current,e)
                last_pre=t
                for bank in tuple(current) if op=='PREA' else [b]:
                    require(t>=earliest[bank],(e,bank,earliest[bank]))
                    if op=='PRE':require(current[bank]==row,e)
                    del current[bank]
                global_gap=t+15
            elif op=='ACT1':
                require(activating is None and b not in current and t>=last_act+4,e)
                require(len(active)<4 or t>=active[0]+16,e)
                active.append(t);last_act=t;activating=(t,b,row)
            elif op=='ACT2':
                require(activating==(t-1,b,row),e)
                activating=None;current[b]=row;earliest[b]=t+34
                global_gap=t+15
            else:
                require(op in ('WR','RD') and current.get(b)==row,e)
                request,i,addr=next(addr_beats)
                require((request['kind']=='write')==(op=='WR') and b==(addr//2048)%16 and row==addr//32768,(e,request,i))
                require(t*1250>=int(request['submit_tick'])*12000,e)
                for g,(previous,kind) in columns.items():
                    gap=4 if g==group else 2
                    if kind=='WR' and op=='RD': gap+=17+(10 if g==group else 5)
                    elif kind=='RD' and op=='WR': gap+=1
                    require(t>=previous+gap,(e,previous,g,gap))
                columns[group]=(t,op)
                earliest[b]=max(earliest[b],t+(47 if op=='WR' else 4))
                if i+1==int(request['beats']):
                    require(int(request['ready_tick'])==((t+19)*1250+11999)//12000,(request,t))
                    observed[request['kind']]+=1
    require(next(addr_beats,None) is None,'trace ended early')
    require(counts['ACT1']==counts['ACT2'] and counts['REF']>0,'command mismatch')
    return dict(commands=dict(counts),transactions=dict(observed),trace_sha256=digest(trace),
                scheduler_log_sha256=digest(path))

def case(h):
    p=root/f'F/verify/build/capture/{h}p30'
    pictures=json.loads((p/'run.json').read_text())['pictures'][:3]
    assert [int(x['key']) for x in pictures]==[1,0,0]
    work=build/f'check{h}'
    work.mkdir(exist_ok=True)
    args=[build/'obj/Vprobe']
    for j,pic in enumerate(pictures):
        args.extend([p/f'{j}.tiled',work/f'{j}.env',pic['fid'],str(pic['reset'])])
    trace=here/f'axi-{h}.csv'
    env=dict(os.environ,LP5_TRACE=str(trace))
    for k in ['BAD_PRIOR','BAD_READBACK']:env.pop(k,None)
    proc=subprocess.run(args,capture_output=True,env=env,text=True,timeout=140)
    (work/'run.log').write_text(proc.stderr+proc.stdout)
    require(proc.returncode==0,proc.stderr[-600:])
    log=iter(proc.stderr.strip().splitlines())
    rows=[]; refs=[];checks=[]; stream=work/'sample.obu'
    with stream.open('wb') as out:
        for j,pic in enumerate(pictures):
            fid=int(pic['fid'],0)
            fields={}
            for mark in ('AXI','PASS'):
                kind,tag,*values=next(log).split()
                require(kind==mark and int(tag,16)==fid and len(values)%2==0,tag)
                fields.update({k:int(v) for k,v in zip(values[::2],values[1::2])})
            expected=15232 if h==480 else 8160
            require(fields['written']==fields['verified']==expected==fields['lp5_writes'] and
                    fields['lp5_reads']==expected*(1+int(j!=0)),fields)
            require(fields['prior_bursts']==(0 if not j else (1008 if h==480 else 540)),fields)
            require(fields['lp5_acts']+fields['lp5_hits']==fields['lp5_reads']+fields['lp5_writes'],fields)
            require(fields['generation']==j+1 and fields['bank']==1-j%2,fields)
            envfile=work/f'{j}.env'; refs.append(work/f'{j}.env.last')
            packet,check=codec.parse_checked(envfile.read_bytes(),fid)
            require(digest(envfile)==digest(p/f'{j}.env') and digest(refs[-1])==digest(p/f'{j}.env.last'),
                    (h,j,'neutral fixture differs'))
            checks.append(check);out.write(packet)
            rows.append(dict(height=h,index=j,key=pic['key'],fid=fid,packet_bytes=len(packet),
                             source_sha256=digest(p/f'{j}.tiled'),record_sha256=digest(refs[-1]),**fields))
    require(not list(log),'unexpected stderr')
    decode=validate(stream,pictures[0]['width'],h,checks,reference=refs)
    stats=audit(trace)
    require(stats['transactions']=={'write':sum(x['write_bursts'] for x in rows),
             'verify':sum(x['verify_bursts'] for x in rows),'prior':sum(x['prior_bursts'] for x in rows)},stats)
    require(stats['commands']['RD']==sum(x['lp5_reads'] for x in rows) and
            stats['commands']['WR']==sum(x['lp5_writes'] for x in rows),stats)
    require(stats['commands']['ACT1']==sum(x['lp5_acts'] for x in rows),stats)
    print(h,len(rows),'frames',stats['transactions'],'both decoders and command replay passed',flush=True)
    return rows,dict(stats,decode=decode)

def main():
    subprocess.run(['sha256sum','--check','--quiet','binary.sha256','monitor.sha256'],cwd=build,check=True)
    subprocess.run(['sha256sum','--check','--quiet','../sources.sha256'],cwd=build/'rtl',check=True)
    subprocess.run([build/'replay'],check=True)
    summary=dict(scope='H RTL, deterministic LPDDR5 simulation, no physical measurements',
                 timing=params(),exe_sha256=digest(build/'obj/Vprobe'),profile_sha256=digest(here/'upstream/lpddr5.py'),
                 decoders=CODECS,sources_sha256=digest(here/'sources.json'),
                 test_sha256={p:digest(here/p) for p in ('replay.cpp','test.sh','verify.py')})
    rows=[]
    for h in (480,360):
        data,summary[str(h)]=case(h)
        rows.extend(data)
    with (here/'frames.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    summary['frame_csv_sha256']=digest(here/'frames.csv')
    (here/'results.json').write_text(json.dumps(summary,indent=2)+'\n')
if __name__=='__main__': main()
