"""Create area-resized RTL inputs for offline run.py interoperability testing."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from requester_capture import BUILD, HERE, SIM, fixed_source
from check_last import require, scalar, validate

sys.path.insert(0,str(HERE.parents[1]))
from C.bench import run

SELECT=(1,3,4,5,6)
COUNT=7
SOURCE=run.source("cam")[0]


def fixture(h):
    w=run.GEOM[h]
    area=run.HostArea480()
    prefix=BUILD/f"camera-{h}"
    prefix.mkdir(exist_ok=True)
    command=[SIM]
    with SOURCE.open("rb") as f:
        for j,k in enumerate(SELECT):
            f.seek(k*run.SIZE)
            raw=f.read(run.SIZE)
            yuv=run.convert(raw,w,h)
            if h==480:
                require(area(raw)==yuv,"OpenCV and optimized host samples differ")
            fid=run.mod.frame_id((17<<24)|j,w,h,30,key=j==0)
            tiled=prefix/f"{j}.tiled"
            tiled.write_bytes(run.mod.pack(yuv,w,h))
            command.extend([tiled,prefix/f"{j}.env",hex(fid),"0"])
    proc=subprocess.run(command,text=True,capture_output=True,check=True,timeout=120)
    (prefix/"transcript.log").write_text(proc.stderr)
    checks=[]
    refs=[]
    stream=prefix/"stream.obu"
    with stream.open("wb") as f:
        for j in range(len(SELECT)):
            fid=run.mod.frame_id((17<<24)|j,w,h,30,key=j==0)
            packet,value=run.mod.parse_checked((prefix/f"{j}.env").read_bytes(),fid)
            f.write(packet)
            refs.append(prefix/f"{j}.env.last")
            checks.append(value)
            require(scalar(refs[-1].read_bytes())==value,"RTL checksum mismatch")
    print(h,validate(stream,w,h,checks,reference=refs))


if __name__=="__main__":
    fixed_source()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(fixture,(360,480)))
