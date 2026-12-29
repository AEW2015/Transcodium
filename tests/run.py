"""Run one 30-picture AV2 stream. Writes only to a fresh directory."""
import argparse,csv,hashlib,json,subprocess
from pathlib import Path
from fixture import frames
root=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('profile',choices=('guard','foil','half2','coast2'))
parser.add_argument('output',type=Path)
parser.add_argument('--input',type=Path,help='30 pictures, raw planar 320x240 I420')
parser.add_argument('--cap',type=int,default=10500,help='native bytes per 30 pictures')
parser.add_argument('--decoder',type=Path,help='stock avmdec executable for visible feedback comparison')
a=parser.parse_args()
if not 9975<=a.cap<=10500:parser.error('expected cap between 9975 and 10500')
exe=root/'build'/a.profile/'obj/Vcore13'
if not exe.is_file():parser.error('run ./build.sh '+a.profile+' first')
if a.input and a.input.stat().st_size!=3456000:parser.error('incorrect raw input size')
raw=a.input.read_bytes() if a.input else b''.join(frames())
d=a.output
d.mkdir(parents=True,exist_ok=False)
def require(value):
    if not value:raise ValueError('stream or reconstruction invariant failed')
with (d/'trace.log').open('wb')as log:
    subprocess.run([exe,'+budget33='+str(a.cap)],input=raw,cwd=d,stderr=log,check=True)
stream=(d/'stream.obu').read_bytes()
fb=(d/'feedback.yuv').read_bytes()
require(len(fb)==30*122880)
visible=b''.join(fb[i+j:i+j+size]for i in range(0,len(fb),122880)for j,size in [(0,76800),(81920,19200),(102400,19200)])
if a.decoder:
    out=subprocess.check_output([a.decoder.resolve(),'--threads=1','--rawvideo','--output-bit-depth=8','-o','-',d/'stream.obu'])
    require(out==visible)
with (d/'core.csv').open()as f:rows=list(csv.DictReader(f))
require(len(rows)==30)
offset=load=peak=0
for i,r in enumerate(rows):
    n=int(r['size'])
    require(int(r['frame'])==i and n>0)
    offset+=n
    load+=n
    peak=max(peak,load)
    load=max(0,load-350)
    require(int(r['balance'])==a.cap-offset and int(r['queue'])==30*load)
require(offset==len(stream)<=a.cap and peak<=2100)
def sha(b):return hashlib.sha256(b).hexdigest()
info=dict(profile=a.profile,frames=len(rows),cap=a.cap,size=offset,source=sha(raw),native=sha(stream),reconstruction=sha(visible),
          decoder_verified=bool(a.decoder),peak_queue=peak,peak_clocks=max(int(r['cycles'])for r in rows))
print(json.dumps(info,indent=2))
(d/'result.json').write_text(json.dumps(info,indent=2)+'\n')
