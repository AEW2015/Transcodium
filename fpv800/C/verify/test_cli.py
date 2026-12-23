#!/usr/bin/env python3
"""Offline interoperability of C/session.sh argument dispatch and C/bench/run.py.

No command runs the session script. The PCIe file, driver, camera, clock
samples and image are fixtures. All outputs live in temporary directories.
"""
from contextlib import redirect_stdout
from dataclasses import replace
import ctypes as ct
from io import StringIO
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic_ns
from types import SimpleNamespace
from unittest.mock import patch

from requester_capture import BUILD,HERE,OUT,fixed_source
from camera_fixture import COUNT,SELECT,SOURCE,run
from check_last import check_scene,filehash


class Camera:
    failure_counts={}
    incomplete=1
    def __init__(self):
        self.reader=SOURCE.open("rb")
        self.t0=monotonic_ns()-COUNT*33333333
        self.rows=[]

    def __call__(self):
        j=len(self.rows)
        k=j+int(j>1)  # Introduce one source gap.
        self.rows.append({"frame_id":k})
        return dict(frame_id=k,ticks=2400000*k,hz=72000000,dequeue_ns=self.t0+j*33333333,
                    raw=run.np.frombuffer(self.reader.read(run.SIZE),run.np.uint8))

    def close(self):
        self.reader.close()


def capture(acquire,n,consume,**options):
    assert n==COUNT and options==dict(strict=False,queue_size=1,drop_stale=True)
    for j in range(n):
        data=acquire()
        if j in SELECT:
            consume(data)
    return dict(frames=n,source_gaps=1,preview_skipped=n-len(SELECT),source_fps=24)


def session_argv(route,digest):
    script=HERE.parent/"session.sh"
    subprocess.run(["bash","-n",script],check=True)
    text=script.read_text()
    assert "\nshift 4\n" in text
    lines=[shlex.split(x.split("|")[0].split(">")[0]) for x in text.splitlines() if " -B C/bench/run.py " in x]
    prefix=["$py","-B","C/bench/run.py","$candidate","$sha","$@"]
    assert lines==[prefix+["--preflight"],prefix]
    return [prefix[2],str(route),digest,"--full"]


def test(root):
    assert __debug__
    fixed_source()
    route=root/"route"
    route.mkdir()
    (route/"routed.bit").write_bytes(b"Temporary offline interface test only")
    digest=filehash(route/"routed.bit")
    argv=session_argv(route,digest)
    planned=list(run.trials(True))
    assert len(planned)==207 and len(list(run.trials(False)))==175
    assert len({t.target for t in planned})==207
    assert sum(t.n for t in planned if t.group=="boardC-full")==29700
    # Only copy the preflight comparison metadata, never write to actual evidence.
    for trial in planned:
        if trial.reference is not None:
            meta=trial.reference/"encode.json"
            dest=root/meta.relative_to(run.E)
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(meta.read_bytes())
    with (patch.object(run,"E",root),patch.object(sys,"argv",argv+["--preflight"]),
          redirect_stdout(StringIO()) as messages):
        run.main()
    assert "Verified native sources and 480p host preparation 207" in messages.getvalue()
    print("PASS preflight, 207 planned trials and all native input digests",flush=True)

    (root/".cache/lattice-camera").mkdir(parents=True)
    marker=root/"proof"
    marker.write_text(str(route))
    (root/"srcversion").write_text("47704A471F952A5A2167B2B")
    (root/"refcnt").write_text("0")
    class DummyPath:
        @staticmethod
        def home():
            return root
        def __new__(cls,value):
            p=Path(value)
            return root/p.name if p.parent==Path("/sys/module/lpc7") else p
    node=root/"dummy"
    session=[]
    def opened(path,flags):
        assert path==node and flags==os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW
        session.append("open")
        return -1
    def close(fd):
        assert fd==-1
        session.append("close")
    mock_os=SimpleNamespace(uname=lambda:SimpleNamespace(nodename="geto"),
                open=opened,close=close,O_RDWR=os.O_RDWR,O_CLOEXEC=os.O_CLOEXEC,O_NOFOLLOW=os.O_NOFOLLOW)
    dispatched=[]
    checked=[]
    active=None
    calls=0
    def transport(fd,cmd,request=None,mutate=None):
        nonlocal calls
        assert fd==-1
        if cmd==run.lpc7.LPC7_RESET:
            session.append("reset")
            return 0
        assert cmd==run.lpc7.LPC7_FRAME and mutate
        inp,output,fid,*empty=run.lpc7.FRAME.unpack(request)
        assert not any(empty)
        j=fid&0xffffff
        assert j==calls
        calls+=1
        assert ct.string_at(inp,run.lpc7.FRAME_BYTES)==(active/f"{j}.tiled").read_bytes()
        envelope=(active/f"{j}.env").read_bytes()
        assert len(envelope)==run.lpc7.ENVELOPE_BYTES
        ct.memmove(output,envelope,len(envelope))
        run.lpc7.FRAME.pack_into(request,0,inp,output,fid,1,2,0,run.lpc7.FRAME_BYTES//4,len(envelope)//4)
        return 0
    real_execute=run.execute
    def short(fd,t,image,prep):
        nonlocal active,calls
        assert image==digest and fd==-1
        dispatched.append(t)
        if not t.live and t.idx!="01":
            return
        assert t.target.is_relative_to(root)
        calls=0
        if t.live:
            active=BUILD/f"camera-{t.height}"
            real_execute(fd,replace(t,n=COUNT),image,prep)
            expected=active/"stream.obu"
            meta=json.loads((t.target/"encode.json").read_text())
            assert meta["source_frames"]==list(SELECT)
            assert meta["capture"]["encode_skips"]==COUNT-len(SELECT)
            assert meta["capture"]["incomplete_usb_slots"]==1 and meta["capture"]["source_gaps"]==1
            assert len(json.loads((t.target/"camera-slots.json").read_text()))==COUNT
            assert meta["capture"]["resize"]==("AVX2 area" if t.fast else "OpenCV area")
        else:
            active=OUT/f"{t.height}p{t.rate}"
            expected=active/"section-0.obu"
            rows=json.loads((active/"run.json").read_text())["pictures"]
            source=run.ROOT/"work"/rows[0]["source"]
            native=root/"short.i420"
            length=run.GEOM[t.height]*t.height*3//2
            with source.open("rb") as data:
                native.write_bytes(data.read(length*len(rows)))
            baseline=dict(native_sha256=filehash(native),obu_sha256=filehash(expected))
            if t.reference is not None:
                assert t.reference.is_relative_to(root)
                (t.reference/"encode.json").write_text(json.dumps(baseline))
            with (patch.object(run,"path",lambda *args:native),
                  patch.object(run,"ids",lambda *args:list(range(len(rows)))),
                  patch.object(run,"input_record",lambda t:baseline)):
                real_execute(fd,t,image,prep)
        assert (t.target/"stream.obu").read_bytes()==expected.read_bytes()
        receipt=check_scene(t.target)
        assert calls==receipt["pictures"]
        checked.append(dict(trial=str(t.target.relative_to(root)),pictures=calls,
                            obu_sha256=receipt["obu_sha256"],decoded_sha256=receipt["decoded_sha256"]))
    with (patch.object(run,"E",root),patch.object(run,"Path",DummyPath),
          patch.object(sys,"argv",argv),patch.object(run,"PROOF",marker),patch.object(run,"NODE",node),
          patch.object(run,"os",mock_os),patch.object(run.fcntl,"ioctl",transport),patch.object(run,"camera",Camera),
          patch.object(run.crosslink_runner,"async_capture",capture),patch.object(run,"execute",short),
          redirect_stdout(StringIO())):
        run.main()
    assert dispatched==planned and len(checked)==19
    assert session==["open"]+["reset"]*(len(checked)+1)+["close"]
    result=dict(status="PASS",evidence="Offline CLI stub with requester envelopes, no board or loader",
                preflight=len(planned),dispatched=len(dispatched),shortened_trials=len(checked),
                replayed_packets=sum(row["pictures"] for row in checked),trials=checked,
                files={n:filehash(HERE/n) for n in ("../session.sh","../bench/run.py","../bench/full.py",
                            "camera_fixture.py","test_cli.py","check_last.py","../lpc7c.py")})
    (HERE/"cli-results.json").write_text(json.dumps(result,indent=2)+"\n")
    print("PASS dispatch",len(dispatched),"shortened trials",len(checked),
          "replayed packets",result["replayed_packets"])


if __name__=="__main__":
    with TemporaryDirectory(dir=BUILD) as tmp:
        test(Path(tmp))
