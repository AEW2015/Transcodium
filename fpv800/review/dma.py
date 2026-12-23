#!/usr/bin/env python3
"""Parse pre-existing requester-level RTL simulations. No hardware access."""
import csv
from hashlib import sha256
from pathlib import Path
import re
import sys
from bounds import SHAPES,FREQ,H2C,C2H

ROOT=Path(__file__).resolve().parents[1]
A=ROOT/"A/build"
B=ROOT/"B/build"
S=ROOT/"evidence/sim"
PASS=r"PASS frame [0-9a-f]+ cycles (\d+) reordered (\d+) stalls (\d+)"
FPS=(30,24,20,15)


def records(arch,w,h,fps,frame,key,packet,digest,segments,path,core=None):
    assert len(segments)==(1 if arch=="A" else {360:1,480:1,540:2,720:2,1080:5}[h])
    assert sha256(packet).hexdigest()==digest
    if core is None: core=packet
    totals=[sum(map(int,items)) for items in zip(*segments)]
    cycles,reordered,stalls=totals
    assert reordered>0 and stalls>0 and cycles>=H2C*len(segments)
    return dict(arch=arch,width=w,height=h,fps=fps,
                stimulus="synthetic" if arch=="A" else "scene_01",
                frame=frame,key=int(key),bytes=len(packet),segments=len(segments),
                h2c_bytes=H2C*len(segments),c2h_bytes=C2H*len(segments),
                dma_cycles=cycles,dma_sim_ms=round(1000*cycles/FREQ,6),
                reordered=reordered,stalls=stalls,core_obu_match=int(core==packet),core_bytes=len(core),
                packet_sha256=digest,log=str(path.relative_to(ROOT)),
                log_sha256=sha256(path.read_bytes()).hexdigest())


def parse_a():
    path=A/"dma.log"
    text=path.read_text()
    cycles=re.findall(PASS,text)
    pictures=re.findall(r"PASS build/dma/(\d+) (\d+)x(\d+)@(\d+) (\d+) bytes, OBU parity (\w+)",text)
    assert len(cycles)==len(pictures)==9
    for i,w,h,fps,n,digest in pictures:
        packet=(A/f"dma/{i}.obu").read_bytes()
        assert len(packet)==int(n)
        yield records("A",int(w),int(h),int(fps),int(i),True,packet,digest,[cycles[int(i)]],path)


def parse_b():
    positions={}
    for name in ("check_unified.log","check_unified_1080.log"):
        path=B/name
        segments=[]
        for line in path.read_text().splitlines():
            if m:=re.fullmatch(PASS,line):
                segments.append(m.groups())
            elif m:=re.fullmatch(r"(\d+) (\d+) (\d+) (\d+) (\d+) (\w+)",line):
                w,h,i,n,ref_size=map(int,m.groups()[:5])
                assert ref_size==((w+63)//64)*((h+63)//64)*16*272
                base=S/f"B-{h}p30/01"
                with (base/"stream.csv").open() as f:
                    z=[int(row["bytes"]) for row in csv.DictReader(f)]
                payload=(base/"stream.obu").read_bytes()
                if i==0:
                    src=(B/f"dma2/test{h}.i420").read_bytes()
                    with (ROOT/f"work/01-{h}p30-30.i420").open("rb") as f:
                        assert src==f.read(len(src))
                simulated=(B/f"dma2/test{h}.obu").read_bytes()
                off=positions.get(h,0)
                positions[h]=off+n
                if i==2: assert off+n==len(simulated)
                offset=sum(z[:i])
                yield records("B",w,h,30,i,i==0,simulated[off:off+n],m[6],segments,path,payload[offset:offset+z[i]])
                segments=[]
        assert not segments


def main():
    for source in (A/"requester.cpp",B/"staged/board_test.cpp"):
        testbench=source.read_text()
        assert "d.codec_clk = (ticks % 3) == 1;" in testbench
        assert "d.tx_ready = (ticks % 5) != 0;" in testbench
    rows=[*parse_a(),*parse_b()]
    assert len(rows)==24
    assert {(v["arch"],v["width"],v["height"]) for v in rows}=={(a,w,h) for a in "AB" for w,h in SHAPES}
    writer=csv.DictWriter(sys.stdout,fieldnames=rows[0])
    writer.writeheader()
    writer.writerows(rows)


if __name__=="__main__":
    main()
