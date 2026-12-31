import hashlib,shutil,json,sys,subprocess,time
from pathlib import Path
base=Path(__file__).resolve().parent
bin=base.parent/'wctl_build/model01/obj/Vhawkeye_pio_replay_tb'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(bin)=='b3ce07cfbf0b207e933eb1fe6a0fd4ff515ff20d9bf2dbfb30ed2d706309f3ac'
name=sys.argv[1]
rows=json.loads((base/(name+'-oracle.json')).read_text())
d=base/('paired-'+name)
d.mkdir()
shutil.copytree(base.parent/'wctl_build/model01/codec-rtl',d/'codec-rtl')
with (d/'sizes.txt').open('x') as f:
 for i,r in enumerate(rows):
  src=base/f"sim-{name}-{r['index']}"
  p=src/'frame-0.prores';o=src/'out-0.hevc'
  assert sha(p)==r['input'] and sha(o)==r['expected']
  (d/f'frame-{i}.prores').symlink_to(p)
  (d/f'frame-{i}.hevc').symlink_to(o)
  print(p.stat().st_size,o.stat().st_size,file=f)
(d/'start_ns').write_text(str(time.time_ns()))
with (d/'trace.log').open('xb') as f:
 rc=subprocess.run(['stdbuf','-oL',bin,f'+fixture={d}','+n=8','+capture=out'],cwd=d,stdout=f,stderr=subprocess.STDOUT).returncode
(d/'exit').write_text(str(rc)+'\n')
(d/'end_ns').write_text(str(time.time_ns()))
assert rc==0 and 'CLOSE_NO_REARM_PASS' in (d/'trace.log').read_text()
assert all(sha(d/f'out-{i}.hevc')==r['expected'] for i,r in enumerate(rows))
print(name,'verified 8')
