"""Offline quality on a saved full HEVC elementary stream and matching ProRes MOV."""
from pathlib import Path
import json,sys,statistics,subprocess,hashlib
ff,hevc,mov,n=sys.argv[1:]
n=int(n)
assert n in (135,900)
g=('[0:v]settb=1/30,setpts=N,format=yuv420p,split=2[a][b];'
   '[1:v]settb=1/30,setpts=N,scale=1920:1080:flags=lanczos+accurate_rnd,format=yuv420p,split=2[c][d];'
   '[a][c]libvmaf=model=version=vmaf_v0.6.1:n_threads=4:log_fmt=json:log_path=vmaf.json:shortest=1:repeatlast=0[v];'
   '[b][d]ssim=stats_file=ssim.log:shortest=1:repeatlast=0[s]')
assert not any(Path(p).exists() for p in ('vmaf.json','ssim.log','quality.json'))
subprocess.run([ff,'-nostdin','-v','error','-xerror','-filter_complex_threads','1','-threads','4','-r','30','-f','hevc','-i',hevc,'-threads','4','-i',mov,'-filter_complex',g,'-map','[v]','-map','[s]','-fps_mode','passthrough','-f','null','-'],check=True)
v=json.loads(Path('vmaf.json').read_text())
s=[dict(z.split(':',1) for z in l.split() if ':' in z) for l in Path('ssim.log').read_text().splitlines()]
assert [int(x['n']) for x in s]==list(range(1,n+1)) and [x['frameNum'] for x in v['frames']]==list(range(n))
r=dict(frames=n,hevc_sha256=hashlib.sha256(Path(hevc).read_bytes()).hexdigest(),vmaf=statistics.mean(x['metrics']['vmaf'] for x in v['frames']),ssim=statistics.mean(float(x['All']) for x in s),version=v['version'])
Path('quality.json').write_text(json.dumps(r,indent=2)+'\n')
print(json.dumps(r))
