"""Offline CLI regression with requester fixtures. No real device or loader calls.

The complete session script gets a syntax check only. Its final argument mapping
feeds board_run.main under temporary storage and mocked open/ioctl functions.
The 30 Hz test uses one scene at all sizes, shortened to two identical synthetic
pictures for A and three Bando pictures for B. Alternate rates check dispatch only.
"""
import ctypes as ct
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import csv
import json
import os
from pathlib import Path
import shlex
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT))
import board_run as run
import last

A=ROOT/"A/build/dma"
B=ROOT/"B/build/dma2"


def session_args(arch,route,digest):
    script=ROOT/"session.sh"
    subprocess.run(["bash","-n",script],check=True)
    text=script.read_text()
    assert "\nshift 4\n" in text
    line=next(x for x in text.splitlines() if " -B board_run.py " in x)
    args=shlex.split(line.split("|")[0])
    assert args==["$py","-B","board_run.py","$arch","$candidate","$sha","$@"]
    result=[args[2],arch,str(route),digest,"--camera-frames","0","--group","fixture","--extended"]
    if arch=="B":result.append("--wide")
    return result


def test_last(root):
    command=[sys.executable,"-B",str(HERE/"last.py"),str(root),"--expect","5","-j","3"]
    data=json.loads(subprocess.check_output(command))
    summary=data["groups"][str(root)]
    assert data["status"]=="PASS" and summary["passed"]==5 and summary["pictures"]==15
    assert summary["keys"]==5 and data["decoders"]==["libdav1d","libaom-av1"]
    # Change an inter-frame LAST digest in a temporary copy, recomputing
    # the trace checksum so rejection tests the decoder comparison itself.
    scene=root/"B-360p30/01"
    table=scene/"stream.csv"
    meta=scene/"encode.json"
    with table.open() as f:
        rows=list(csv.DictReader(f))
    rows[1]["last_sha256"]="0"*64
    with table.open("w") as f:
        writer=csv.DictWriter(f,fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    original=json.loads(meta.read_text())
    original["trace_sha256"]=sha256(table.read_bytes()).hexdigest()
    meta.write_text(json.dumps(original))
    check=subprocess.run([sys.executable,"-B",str(HERE/"last.py"),str(scene)],capture_output=True)
    assert check.returncode==1
    failure=json.loads(check.stdout)
    assert failure["status"]=="FAIL_OR_INCOMPLETE" and "frame 1 LAST mismatch" in str(failure["issues"])
    packer=last.Repack(640,360)
    packer.raw[-1]=1  # rightmost V sample on the last padded line
    try:
        packer.digest()
    except ValueError as err:
        assert "nonconstant" in str(err)
    else:
        raise AssertionError("chroma drift in padded area was accepted")
    print(f"PASS uncropped LAST verification • {summary['pictures']} pictures • {summary['last_bytes']} bytes • both negative tests")


def test(arch):
    with TemporaryDirectory(dir=HERE) as tmp:
        base=Path(tmp)
        route=base/arch/"route"
        route.mkdir(parents=True)
        (base/".cache/lattice-camera").mkdir(parents=True)
        marker=base/"test-marker"
        marker.write_text(str(route))
        stub=b"offline CLI fixture only"
        (route/"routed.bit").write_bytes(stub)
        digest=sha256(stub).hexdigest()
        module=base/"test-driver"
        module.mkdir()
        (module/"srcversion").write_text("47704A471F952A5A2167B2B")
        (module/"refcnt").write_text("0")
        def path_factory(p):
            p=Path(p)
            if p.parent==Path("/sys/module/lpc7"):
                return module/p.name
            return p
        sessions=[]
        requests=[]
        dispatch=[]
        node=base/"absent"
        def opened(name,flags):
            assert name==node and flags==os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW
            sessions.append("open")
            return -1
        def close(fd):
            assert fd==-1
            sessions.append("close")
        mock_os=SimpleNamespace(uname=lambda:SimpleNamespace(nodename="geto"),
                open=opened,close=close,O_RDWR=os.O_RDWR,O_CLOEXEC=os.O_CLOEXEC,O_NOFOLLOW=os.O_NOFOLLOW)
        def fail_camera():
            raise AssertionError("camera called during file-only test")
        def transport(fd,cmd,request=None,mutate=None):
            assert fd==-1
            if cmd==run.lpc7.LPC7_RESET:
                sessions.append("reset")
                return 0
            assert cmd==run.lpc7.LPC7_FRAME and mutate
            inp,output,fid,*empty=run.lpc7.FRAME.unpack(request)
            assert not any(empty)
            h=list(run.GEOM)[fid>>56]
            j=fid&0xffffff
            assert (fid>>24)&0xffffffff==1
            data=ct.string_at(inp,run.lpc7.FRAME_BYTES)
            if arch=="A":
                stem=A/str(list(run.GEOM).index(h)+1)
                assert data==stem.with_suffix(".tiled").read_bytes()
                envelope=bytearray(stem.with_suffix(".env").read_bytes())
                footer=64
            else:
                segment=data[3]-0x30
                stem=B/f"test{h}-{j}-{segment}"
                assert data==stem.with_suffix(".in").read_bytes()
                envelope=bytearray(stem.with_suffix(".out").read_bytes())
                footer=16
            n=struct.unpack_from("<I",envelope,524276)[0]
            struct.pack_into("<Q",envelope,n-footer,fid)
            assert len(envelope)==run.lpc7.ENVELOPE_BYTES
            ct.memmove(output,bytes(envelope),len(envelope))
            run.lpc7.FRAME.pack_into(request,0,inp,output,fid,1,2,0,len(data)//4,len(envelope)//4)
            requests.append(h)
            return 0
        for k,h in enumerate(run.GEOM,1):
            if arch=="A":
                (base/f"{h}.i420").write_bytes((A/f"{k}.i420").read_bytes()*2)
        for h in (360,480):
            stream=ROOT/f"work/01-{h}p30-90.i420"
            metadata=base/f"extended/{arch}-{h}p30/01/encode.json"
            metadata.parent.mkdir(parents=True)
            if stream.is_file():
                source=ROOT/f"evidence/extended/{arch}-{h}p30/01/encode.json"
                metadata.write_bytes(source.read_bytes())
            else:
                # A fully isolated fixture remains usable after work files are discarded.
                stream=base/f"placeholder{h}"
                stream.write_bytes(b"dispatch check")
                metadata.write_text(json.dumps(dict(start=405,native_sha256=run.sha(stream))))
        def path_for(idx,h,rate,n):
            assert idx=="01" and rate==30
            if n==90:
                stream=ROOT/f"work/01-{h}p30-90.i420"
                return stream if stream.is_file() else base/f"placeholder{h}"
            return base/f"{h}.i420" if arch=="A" else B/f"test{h}.i420"
        execute=run.execute
        def run_short(a,fd,mod,d,idx,h,rate,n,image):
            assert a==arch and image==digest and fd==-1
            if idx=="cam":
                assert n==30
                return
            assert idx=="01"
            if n==90:
                assert rate==30 and h<=480 and d.parent.parent.name=="fixture-extended"
                dispatch.append((90,h))
                return
            assert n==30
            dispatch.append((rate,h))
            if rate==30:
                execute(a,fd,mod,d,idx,h,rate,2 if arch=="A" else 3,image)
        with (patch.object(run,"Path",path_factory),patch.object(run,"H",base),
              patch.object(run,"E",base),patch.object(run,"PROOF",marker),
              patch.object(run,"NODE",node),patch.object(run,"os",mock_os),
              patch.object(run.fcntl,"ioctl",transport),patch.object(run,"camera",fail_camera),
              patch.object(run,"execute",run_short),patch.object(run,"prepare",lambda *a:None),
              patch.object(run,"path",path_for),patch.object(run,"SCENES",{"01":"offline fixture","cam":"dispatcher only"}),
              patch.object(sys,"argv",session_args(arch,route,digest)),redirect_stdout(StringIO())):
            run.main()
        assert dispatch==[(r,h) for r in (30,24,20,15) for h in run.GEOM if r==30 or h<=480]+[(90,360),(90,480)]
        assert sessions==["open"]+6*["reset"]+["close"]
        assert len(requests)==(10 if arch=="A" else 33)
        for k,h in enumerate(run.GEOM,1):
            d=base/"fixture"/f"{arch}-{h}p30/01"
            output=(d/"stream.obu").read_bytes()
            expected=(A/f"{k}.obu").read_bytes()*2 if arch=="A" else (B/f"test{h}.obu").read_bytes()
            assert output==expected
            assert json.loads((d/"encode.json").read_text())["obu_sha256"]==sha256(expected).hexdigest()
        if arch=="B":test_last(base/"fixture")
        print(f"PASS {arch} • 5 native profiles • {len(requests)} simulated transactions • both decoders • 13 dispatch cases")


if __name__=="__main__":
    for candidate in ("A","B"):
        test(candidate)
