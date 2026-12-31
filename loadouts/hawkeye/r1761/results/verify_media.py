"""Offline. Run in the evidence directory with the directory of the two saved elementary streams and an FFmpeg executable."""
from pathlib import Path
import json,sys,hashlib,subprocess
sha=lambda b:hashlib.sha256(b).hexdigest()
for name in ('camera','bunny'):
 r=json.loads(Path(name+'-result.json').read_bytes())
 stream=Path(sys.argv[1])/(name+'.hevc')
 assert sha(stream.read_bytes())==r['output_sha256']
 with stream.open('rb') as f:
  for p in json.loads(Path(name+'-packets.json').read_bytes()):
   assert sha(f.read(p['bytes']))==p['sha256']
  assert not f.read(1)
 cmd=[sys.argv[2],'-nostdin','-v','error','-xerror','-threads','2','-f','hevc','-i',str(stream),'-pix_fmt','yuv420p','-f','framehash','-']
 output=subprocess.check_output(cmd)
 def hashes(b):
  return [x.split(b',')[-1].strip() for x in b.splitlines() if x and not x.startswith(b'#')]
 ref=Path(name+'-decoded.framehash').read_bytes()
 assert sha(ref)==r['decoded_framehash_sha256']
 assert len(hashes(output))==r['pictures'] and hashes(output)==hashes(ref)
 print(name,r['pictures'],'encoded packet hashes and decoded I420 hashes match')
