"""Short replay through the archived LPC7 requester for the same F bitstream."""
from trial import HERE,ROOT,sha,Policy,w,h,size,sys,json,csv,subprocess,data,validate,FF,st
from F.verify.requester_capture import c, SIM, fixed_source
from F.bench.key_policy import KeyPolicy
from tempfile import TemporaryDirectory
from pathlib import Path

def check(scene, n=5):
    folder=HERE/'requester'/scene
    folder.mkdir(exist_ok=True,parents=True)
    bits=folder/'stream.obu'
    gain_policy=Policy(w,h)
    cadence=KeyPolicy(90,auto_cut=True)
    keys=[]
    checks=[]
    sizes=[]
    oracle=[]
    cmd=[SIM]
    with TemporaryDirectory(dir=folder) as tmp:
        tmp=Path(tmp)
        with data(scene)[0].open('rb') as src:
            for i in range(n):
                raw=src.read(size)
                key=cadence.select((w,h),raw)
                pic,gain=gain_policy.apply(raw)
                fid=c.frame_id((gain<<48)|(int(scene)<<24)|i,w,h,30,key)
                ip=tmp/f'{i}.tiled'
                op=tmp/f'{i}.env'
                ip.write_bytes(c.pack(pic,w,h))
                cmd.extend([ip,op,str(fid),'0'])
                keys.append((op,fid))
                cadence.accept((w,h),key)
        completed=subprocess.run(cmd,check=True,capture_output=True,cwd=tmp)
        (folder/'transcript.log').write_bytes(completed.stderr+completed.stdout)
        with bits.open('wb') as output:
            for op,fid in keys:
                packet,digest=c.parse_checked(op.read_bytes(),fid)
                output.write(packet)
                checks.append(digest)
                sizes.append(len(packet))
                oracle.append(Path(str(op)+'.last'))
        report=validate(bits,w,h,checks,reference=oracle,ff=FF)
    assert all(z*30<=100000 for z in sizes)
    trial=HERE/'runs/final-90'/scene
    with (trial/'stream.csv').open() as f:
        other=list(csv.DictReader(f))[:n]
    delta=[s-int(r['bytes']) for s,r in zip(sizes,other,strict=True)]
    report.update(image=sha(ROOT/'F/build/route1/routed.bit'),simulator=sha(SIM),
       policy=sha(HERE/'policy.py'),helper=sha(HERE/'detail.so'),raw_checks=checks,
       packet_bytes=sizes,delta_bytes_vs_core=delta,
       matched_last_checks=sum(ch==r['last_check128'] for ch,r in zip(checks,other)))
    (folder/'receipt.json').write_text(json.dumps(report,indent=2))
    print(scene,'full requester',n,'pictures',sizes,'delta vs direct',delta,flush=True)

if __name__=='__main__':
    fixed_source()
    for scene in ['01','02']:check(scene)
