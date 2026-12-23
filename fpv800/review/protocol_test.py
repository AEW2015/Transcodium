"""Offline camera receipt regression using saved simulated requester vectors.

No devices, synthetic capture times and selection. Temporary data never enters
the measurement tree. No performance claims may be made from this test.
"""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from time import monotonic_ns
from unittest.mock import patch

import protocol
import last
from protocol import HERE
sys.path.insert(0,str(HERE.parent))
import board_run
import score

CASES=HERE.parent/"B/build/dma2"
ORDER=(0,0,1,1,2)
SELECT=(1,3,4)


class Camera:
    failure_counts={}
    incomplete=1

    def __init__(self):
        self.images=(CASES/"test1080.i420").read_bytes()
        self.samples=iter(enumerate(ORDER))
        self.t0=monotonic_ns()-200_000_000

    def __call__(self):
        i,k=next(self.samples)
        return dict(frame_id=8+i+(i>1),ticks=2400000*(1+i+(i>1)),hz=72000000,
                    dequeue_ns=self.t0+i*33333333,raw=board_run.np.frombuffer(
                           self.images,board_run.np.uint8,score.SIZE,k*score.SIZE).copy())

    def close(self):
        pass


def capture(acquire,n,consume,**kwargs):
    assert n==len(ORDER)
    for i in range(n):
        data=acquire()
        if i in SELECT:
            consume(data)
    return dict(frames=n,source_gaps=1,preview_skipped=n-len(SELECT),source_fps=24)


def frame_stub(fd,buf,fid,split):
    assert fd==-1 and not split
    start=monotonic_ns()
    j=fid&0xffffff
    segment=buf[3]-0x30
    name=CASES/f"test1080-{j}-{segment}"
    assert name.with_suffix(".in").read_bytes()==buf
    out=bytearray(name.with_suffix(".out").read_bytes())
    length=struct.unpack_from("<I",out,524276)[0]
    # Simulated fixtures used a fixed ID. Rebind the trailer to this callback.
    struct.pack_into("<Q",out,length-16,fid)
    return board_run.lpc7.Upper(fid,1,bytes(out),start,monotonic_ns(),131072)


def reset_stub(fd,cmd):
    assert fd==-1 and cmd==board_run.lpc7.LPC7_RESET


def check():
    mod=board_run.load_driver("B",True)
    with TemporaryDirectory(dir=HERE) as tmp:
        root=Path(tmp)
        (root/"work").mkdir()
        out=root/"fixture/B-1080p30/cam"
        with (patch.object(board_run,"E",root),
              patch.object(board_run,"send_lpc7",frame_stub),
              patch.object(board_run.fcntl,"ioctl",reset_stub),
              patch.object(board_run,"camera",Camera),
              patch.object(board_run.crosslink_runner,"async_capture",capture),
              redirect_stdout(StringIO())):
            board_run.execute("B",-1,mod,out,"cam",1080,30,len(ORDER),"offline fixture",True)
        assert (out/"stream.obu").read_bytes()==(CASES/"test1080.obu").read_bytes()
        with patch.object(score,"ROOT",root):
            score.score_dir(out)
        report=protocol.one(out,{})
        assert last.check_scene(out)["pictures"]==3
        assert report["pictures"]==3 and report["source_ticks"]==5
        trace=json.loads((out/"scores.json").read_text())
        assert trace["held_source"]==[-1,1,1,3,4] and trace["held_vmaf"][0]==0
        trace["d50_source"][0]=1
        (out/"scores.json").write_text(json.dumps(trace))
        try:
            protocol.one(out,{})
        except ValueError as err:
            assert str(err)=="d50 presentation IDs",err
        else:
            raise RuntimeError("Accepted a future picture")
    print("PASS simulated segmented B capture, 2 skipped frames, 1 source gap, dual decode, blank and future-frame checks")


if __name__=="__main__":
    check()
