"""Replay the archived camera fixture and verify native sample placement."""
from csv import DictWriter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys

from camera_fixture import SOURCE, SIZE, SELECT, GEOM, convert, mod, BUILD, HERE
from C import lpc7c as old
from check_last import filehash, require, validate, scalar


def check(root,h):
    w=GEOM[h]
    blocks=(h+63)//64*((w+63)//64)*16
    folder=BUILD/f"camera-{h}"
    target=root/f"H-{h}p30"/"cam"
    target.mkdir(parents=True)
    packets=[]
    table=[]
    refs=[]
    checks=[]
    with SOURCE.open("rb") as src:
        for j,k in enumerate(SELECT):
            src.seek(k*SIZE)
            raw=src.read(SIZE)
            native=convert(raw,w,h)
            contiguous=old.pack(native,w,h)
            interleaved=b"".join(contiguous[b*384:(b+1)*384]+bytes([128])*256 for b in range(blocks))
            expected=interleaved+bytes([128])*(mod.H2C-len(interleaved))
            require(expected==mod.pack(native,w,h)==(folder/f"{j}.tiled").read_bytes(),"pack mismatch")
            fast=mod.np
            try:
                mod.np=None
                require(mod.pack(native,w,h)==expected,"scalar pack mismatch")
            finally:
                mod.np=fast
            fid=mod.frame_id((17<<24)|j,w,h,30,key=j==0)
            env=(folder/f"{j}.env").read_bytes()
            packet,value=mod.parse_checked(env,fid)
            prev=folder/f"{j}.env.last"
            refs.append(prev)
            require(scalar(prev.read_bytes())==value,"record checksum mismatch")
            checks.append(value)
            packets.append(packet)
            table.append(dict(frame=j,frame_id=fid,bytes=len(packet),requests=1,key=int(j==0),
                              q=160,read_bytes=0,write_bytes=0,last_check128=value))
    stream=target/"stream.obu"
    stream.write_bytes(b"".join(packets))
    require(stream.read_bytes()==(folder/"stream.obu").read_bytes(),"fixture packet mismatch")
    with (target/"stream.csv").open("w") as f:
        writer=DictWriter(f,fieldnames=list(table[0]))
        writer.writeheader()
        writer.writerows(table)
    meta=dict(arch="H",width=w,height=h,fps=30,scene="cam",source_frames=SELECT,
              archived_camera_fixture=True,obu_sha256=filehash(stream),trace_sha256=filehash(target/"stream.csv"))
    (target/"encode.json").write_text(json.dumps(meta))
    proof=validate(stream,w,h,checks,reference=refs)
    require(proof==json.loads((folder/"camera.json").read_text()),"changed camera receipts")
    counters={"reads":0,"writes":0,"rd_holds":0,"tx_stalls":0}
    for line in (folder/"transcript.log").read_text().splitlines():
        status,fid,*fields=line.split()
        info={name:int(val) for name,val in zip(fields[::2],fields[1::2],strict=True)}
        if status=="AXI":
            require(info["verified"]==info["written"]==(8160 if h==360 else 15232),"AXI byte count")
            continue
        require(status=="PASS" and info["prefix_beats"]==61440,"invalid status or prefix")
        for key in counters:
            counters[key]+=info[key]
    proof.update(**counters)
    return proof


if __name__=="__main__":
    with TemporaryDirectory(dir=BUILD) as scratch:
        root=Path(scratch)
        reports={str(h):check(root,h) for h in (360,480)}
        cmd=[sys.executable,"-B",HERE/"check_last.py",root,"-j","2","--expect","2"]
        receipt=json.loads(subprocess.check_output(cmd))
        require(receipt["status"]=="PASS" and receipt["groups"][str(root)]["pictures"]==10,"checker CLI mismatch")
    result=dict(status="PASS",evidence="Archived camera inputs through static Verilator requester",selected=SELECT,
                source=str(SOURCE),reports=reports,decoders=receipt["decoders"],cli_passed=10,
                sha256={path:filehash(HERE/path) for path in ("../lpc7h.py","camera_fixture.py","check_camera.py","check_last.py")})
    (HERE/"camera-results.json").write_text(json.dumps(result,indent=2)+'\n')
    print("PASS 10 archived camera pictures, reference packing, scalar packing, both decoders and checker CLI")
