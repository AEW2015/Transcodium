"""Verify cycle and byte identity to the exact baseline H P6 replay, plus an abort edge."""
from pathlib import Path
import sys, os, json, tempfile, subprocess
from hashlib import sha256
D=Path(__file__).resolve().parent
P=D.parent
assert __debug__
def fingerprint(p):
    return sha256(p.read_bytes()).hexdigest()
assert fingerprint(P/'verify.py')=='bccbbf55374a554787cc241d73ac37029ba3077b834fa2bc1ca3eba8ceb73981'
assert fingerprint(D/'baseline.sha256')=='9b6ca81b97a8a167b86984514bbb1d647b9f9918a024d1e96b2b9cc70407da5f'
baseline={}
for line in (D/'baseline.sha256').read_text().splitlines():
    h,n=line.split()
    assert fingerprint(D/n)==h
    baseline[Path(n).stem]=h
sys.path.insert(0,str(P))
import verify as harness
assert harness.HERE==P
harness.HERE=D
exe=D/'H_p6/Vprobe'
assert fingerprint(exe)==(D/'H_p6/binary.sha256').read_text().split()[0]
os.environ['SOL_MODE']='6'
for k in ('PULSE_ABORT','BAD_READBACK','BAD_PRIOR','OLD_SIZE'):
    os.environ.pop(k,None)

with tempfile.TemporaryDirectory(dir=D) as x:
    src=Path(x)/'x.in'
    dst=Path(x)/'y.env'
    src.write_bytes(harness.frames()[0][:harness.H2C])
    proc=subprocess.run([exe,src,dst,'0x21015f0001000000','0'],
        env={**os.environ,'PULSE_ABORT':'1'},timeout=30,text=True,capture_output=True)
    print(proc.returncode,proc.stdout,proc.stderr,flush=True)
    assert proc.returncode==42 and proc.stdout.strip()=='ABORT_SUPPRESSED_READY'
    assert proc.stderr.strip()=='ABORT sample at 512 DMA words issued, 0 returned, 0 written'
    abort=dict(exit=proc.returncode,stdout=proc.stdout.strip(),stderr=proc.stderr.strip())

matched={}
for name in ('pair','OLD_SIZE','cold','first_pad','last_pad','guard_head','guard_tail',
             'reset_inter','BAD_READBACK','BAD_PRIOR'):
    r=harness.check(('H',name))
    matched[name]=sha256((json.dumps(r,indent=2)+'\n').encode()).hexdigest()
    assert matched[name]==baseline[name],(r,json.loads((P/'H_p6'/(name+'.json')).read_text()))
    if name=='pair':
        pair=r
assert matched==baseline
result=dict(kind='Verilator RTL',input_hashes=fingerprint(D/'H_p6/inputs.sha256'),
            executable=fingerprint(exe),abort_edge=abort,matched=matched,pair=pair)
(D/'verified.json').write_text(json.dumps(result,indent=2)+'\n')
print('PASS',len(matched),'matches plus directed abort edge')
