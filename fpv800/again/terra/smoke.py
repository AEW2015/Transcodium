"""Exercise the same scoring CLI on a real 90-frame simulated bitstream."""
from pathlib import Path
from tempfile import TemporaryDirectory
import csv,hashlib,json,time,os,sys,subprocess
HERE=Path(__file__).resolve().parent
def run(i,n=90,tasks=False):
    name=f'mixcdef-5-{i}-{n}-g1-aq15-cdef0'
    trial=HERE/'results'/name
    stream=HERE/'build/streams'/(name+'.obu')
    meta=json.loads((trial/'results.json').read_text())
    with (trial/'stream.csv').open()as f:r=list(csv.DictReader(f))
    assert n==len(r) and n<=90 and meta['late']==0
    src=Path.home()/f'Videos/certuspro-suite/unique/raw/{i}.i420'
    from release import replay
    admitted,summary=replay(r,stream.read_bytes())
    assert summary['late']==0
    trace=dict(selected=list(range(n)),bytes=[int(t['bytes'])for t in r],
               d50_source=list(range(n)),delay_ms=[t['delay_ms']for t in admitted],
               arrival_ms=[t['arrival_ms']for t in admitted])
    for k in ('vmaf','neg','ssim'):trace['d50_'+k]=[float(t[k])for t in r]
    with TemporaryDirectory(dir=HERE/'build')as tmp:
        folder=Path(tmp)
        (folder/'stream.csv').symlink_to(trial/'admitted.csv')
        (folder/'stream.obu').symlink_to(stream)
        (folder/'scores.json').write_text(json.dumps(trace))
        record=dict(arch='H',height=480,width=854,fps=30,scene=i,entry='sim_g001c5q15',source=str(src),live=False,timeline=n,start=0,
            source_frames=list(range(n)),trace_sha256=hashlib.sha256((trial/'admitted.csv').read_bytes()).hexdigest(),obu_sha256=meta['obu_sha256'])
        (folder/'encode.json').write_text(json.dumps(record))
        output=HERE/'results'/(os.environ.get('RUN_LABEL','guarded')+'-'+i+'.json')
        cmd=[sys.executable,'-B',HERE/'score.py',folder,'--output',output]
        if tasks:cmd.append('--tasks')
        subprocess.run(cmd,check=True)
if __name__=='__main__':
    for clip in sys.argv[1:] or ('01','02'):run(clip,tasks=True)
