"""K's added profile bits and end-of-record checks, using the same verifier."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from test import PROFILES, SIZES, BUILD, SIM, HERE, ROOT, host, require, sha

def frame(h,key=True,extra=0,damage=False):
    w=SIZES[PROFILES[h]][0]
    fid=host.frame_id(0,w,h,30,key)|extra
    with (ROOT/'work'/f'01-{h}p30-30.i420').open('rb') as f:
        buf=host.pack(f.read(w*h*3//2),w,h)
    if damage:
        buf=bytearray(buf)
        buf[2111*640+639]^=1
    return fid,buf

def failcase(name,items,inject=False):
    env=os.environ.copy()
    env.pop('BAD_READBACK',None)
    if inject:
        env['BAD_READBACK']='1'
    with tempfile.TemporaryDirectory(dir=BUILD) as run:
        run=Path(run);args=[SIM]
        for j,(fid,buf) in enumerate(items):
            src,dest=run/f'{j}.tiled',run/f'{j}.env'
            src.write_bytes(buf)
            args.extend([src,dest,hex(fid),'0'])
        proc=subprocess.run(args,capture_output=True,text=True,env=env,timeout=120)
        log=proc.stdout+proc.stderr
        (BUILD/f'{name}.log').write_text(log)
        match=re.search('REJECT error_code=(\\d+) generation=(\\d+) first_payload=0 writes=(\\d+)',log)
        require(proc.returncode==1 and match and 'status=81' in log and not dest.exists(),log)
        code,gen,partial=map(int,match.groups())
        require(gen==len(items)-1 and partial<=122880,'invalid commit or released payload')
        require(not inject or code==10,'AXI readback error missing')
        print(name,code,gen,partial,flush=True)
        return dict(error_code=code,prior_commits=gen,prefix_dwords=partial)

def main():
    require(sha(SIM)==json.loads((HERE/'results.json').read_text())['simulator_sha256'],'changed executable')
    result={
       'reserved':failcase('reserved',[frame(1080,extra=1<<56)]),
       'bad_rate':failcase('bad_rate',[frame(540,extra=8<<56)]),
       'cold_inter':failcase('cold_inter',[frame(1080,False)]),
       'late_pad':failcase('late_pad',[frame(540,damage=True)]),
       'readback':failcase('readback',[frame(540)],True),
       'size_alias':failcase('size_alias',[frame(360),frame(1080,False)])}
    (HERE/'rejections.json').write_text(json.dumps(result,indent=2)+'\n')
if __name__=='__main__':
    main()
