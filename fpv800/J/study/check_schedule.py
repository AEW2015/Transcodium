"""Quantify schedule sensitivity against the first five complete J requester captures."""
from hashlib import sha256
import csv
import json
from pathlib import Path
import struct
import subprocess
import sys
from prepare import HERE,ROOT,BUILD,SIM,NATIVE,LAST,sha,require
sys.path.insert(0,str(ROOT))
from B.encode import packet

d=BUILD/'calibration'
d.mkdir(exist_ok=True)
inputs=ROOT/'work/01-540p30-30.i420'
captured=ROOT/'J/verify'
cases=[r for r in csv.DictReader((captured/'frames.csv').open()) if r['height']=='540']
require(len(cases)==5,'expected exactly five full requester cases')
src=d/'source.i420'
with src.open('wb') as dst,inputs.open('rb') as source:
    for r in cases:
        raw=source.read(NATIVE)
        require(sha256(raw).hexdigest()==r['raw_sha256'],'mismatched source')
        dst.write(raw)
subprocess.run([SIM,src,d/'tiles',d/'last'],check=True)
results=[]
with (d/'tiles').open('rb') as tiles,(d/'last').open('rb') as records:
    for j,r in enumerate(cases):
        size,cycles,first,key,reads,writes=struct.unpack('<6I',tiles.read(24))
        require(key==(j==0) and writes==LAST,'unexpected frame')
        data=packet(tiles.read(size),960,540,160,key)
        match=sha256(data).hexdigest()==r['packet_sha256']
        refs=records.read(LAST)
        expected=captured/'build/capture/540p30'/f'{j}.env.last'
        results.append(dict(frame=j,requester_bytes=int(r['packet_bytes']),core_bytes=len(data),
                            packet_match=match,last_match=refs==expected.read_bytes(),
                            raw_sha256=r['raw_sha256'],core_sha256=sha256(data).hexdigest(),
                            requester_sha256=r['packet_sha256']))
    require(not tiles.read(1) and not records.read(1),'unexpected trailing data')
(HERE/'results/schedule.json').write_text(json.dumps(results,indent=2)+'\n')
print('Packet matches',sum(r['packet_match'] for r in results),'LAST matches',
      sum(r['last_match'] for r in results),'of',len(results),flush=True)
