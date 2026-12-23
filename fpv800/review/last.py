#!/usr/bin/env python3
"""Read-only B reference check from uncropped AV1 pictures and LPC7 record digests.

Pass evidence group names or paths to a group, profile, or individual scene.
The default is both dav1d and libaom. No simulator, board or driver imports.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import time

import numpy as np

HERE=Path(__file__).resolve().parent
EVIDENCE=HERE.parent/"evidence"
FF=Path(sys.executable).with_name("ffmpeg")
CODECS=("libdav1d","libaom-av1")
SHAPES={360:640,480:854,540:960,720:1280,1080:1920}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def filehash(path):
    with path.open("rb") as data:
        digest=sha256()
        for block in iter(lambda:data.read(1024*1024),b""):
            digest.update(block)
    return digest.hexdigest()


class Repack:
    """Invert the decoder pixel layout into 272-byte LAST records.

    Traverse 64x64 superblocks in raster order, then their 16x16 blocks in
    Morton order. Each record holds sixteen luma columns, two constant
    chroma levels and fourteen zero bytes, including all coded padding.
    """
    def __init__(self,w,h):
        self.cols=(w+63)//64
        self.rows=(h+63)//64
        self.n=self.rows*self.cols*16
        self.raw=bytearray(self.n*384)
        self.records=np.zeros((self.n,272),dtype=np.uint8)
        self.block_shape=(self.rows,self.cols,2,2,2,2)
        self.y=np.frombuffer(self.raw,dtype=np.uint8,count=self.n*256).reshape(
            self.rows,2,2,16,self.cols,2,2,16).transpose(0,4,1,5,2,6,7,3)
        self.y_out=self.records[:,:256].reshape(*self.block_shape,16,16)
        self.uv=np.frombuffer(self.raw,dtype=np.uint8,offset=self.n*256).reshape(
            2,self.rows,2,2,8,self.cols,2,2,8)
        self.uv_out=self.records[:,256:258].reshape(*self.block_shape,2)

    def digest(self):
        self.y_out[:]=self.y
        # Every coded chroma block must be constant. Checking only the top
        # left sample could hide drift elsewhere in the prediction loop.
        levels=self.uv[:,:,:,:,0,:,:,:,0]
        if not np.all(self.uv==levels[:,:,:,:,None,:,:,:,None]):
            raise ValueError("nonconstant decoded 8x8 chroma block")
        self.uv_out[:]=levels.transpose(1,4,2,5,3,6,0)
        return sha256(self.records).hexdigest()


def decode(directory,codec,rows,packer,ff=FF):
    cmd=[str(ff),"-hide_banner","-nostdin","-v","error","-xerror","-threads","1",
         "-filter_threads","1","-c:v",codec,"-f","obu","-i",str(directory/"stream.obu"),
         "-fps_mode","passthrough","-pix_fmt","yuv420p","-threads","1","-f","rawvideo","-"]
    frame_bytes=len(packer.raw)
    digest=sha256()
    with subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
        try:
            for j,row in enumerate(rows):
                n=proc.stdout.readinto(packer.raw)
                if n!=frame_bytes:
                    raise ValueError(f"{codec} frame {j} expected {frame_bytes} bytes, received {n}")
                try:
                    actual=packer.digest()
                except ValueError as err:
                    raise ValueError(f"{codec} frame {j} {err}") from err
                expected=row["last_sha256"]
                require(actual==expected,f"{codec} frame {j} LAST mismatch, decoded {actual}, returned {expected}")
                digest.update(packer.raw)
            require(not proc.stdout.read(1),f"{codec} returned extra picture data")
            rc=proc.wait(timeout=10)
            require(rc==0,f"{codec} decoder exited with code {rc}")
        except Exception as err:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            detail=proc.stderr.read(1024).decode(errors="replace").strip()
            if detail:
                raise ValueError(f"{err} ({detail})") from err
            raise
    return digest.hexdigest()


def check_scene(directory,decoders=CODECS,ff=FF):
    directory=Path(directory)
    meta=json.loads((directory/"encode.json").read_text())
    require(meta["arch"]=="B","requires a B stream with external LAST")
    w,h=meta["width"],meta["height"]
    require(SHAPES.get(h)==w,"unsupported visible geometry")
    table=directory/"stream.csv"
    stream=directory/"stream.obu"
    require(filehash(table)==meta["trace_sha256"],"stream.csv digest mismatch")
    require(filehash(stream)==meta["obu_sha256"],"stream.obu digest mismatch")
    with table.open() as f:
        rows=list(csv.DictReader(f))
    require(len(rows)==len(meta["source_frames"])>0,"frame count mismatch")
    require(sum(int(row["bytes"]) for row in rows)==stream.stat().st_size,"payload byte count mismatch")
    packer=Repack(w,h)
    for i,row in enumerate(rows):
        require(int(row["frame"])==i,"frame order mismatch")
        require(re.fullmatch("[0-9a-f]{64}",row.get("last_sha256","")),f"frame {i} missing LAST digest")
        require(int(row["key"])==int(i%meta["fps"]==0),f"frame {i} unexpected key cadence")
        require(int(row["requests"])==(packer.n+1919)//1920,f"frame {i} segment count")
        require(int(row["write_bytes"])==packer.n*(264 if packer.n>1920 else 272),f"frame {i} return size")
        require(int(row["read_bytes"])==(0 if int(row["key"]) else packer.n*272),f"frame {i} LAST input size")
    hashes=[decode(directory,c,rows,packer,ff) for c in decoders]
    require(len(set(hashes))==1,"uncropped decoder outputs differ")
    return dict(pictures=len(rows),keys=sum(int(row["key"]) for row in rows),
                coded_width=64*packer.cols,coded_height=64*packer.rows,
                last_bytes=len(rows)*packer.n*272,decoded_sha256=hashes[0],
                obu_sha256=meta["obu_sha256"],trace_sha256=meta["trace_sha256"])


def scenes(group):
    root=Path(group)
    if not root.is_dir():
        root=EVIDENCE/group
    if not root.is_dir():
        raise ValueError(f"missing input directory {root}")
    return sorted({path.parent for pattern in ("encode.json","*/encode.json","B-*/*/encode.json")
                   for path in root.glob(pattern) if path.parent.parent.name.startswith("B-")})


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("groups",nargs="+")
    p.add_argument("-j","--jobs",type=int,default=2)
    p.add_argument("--decoder",choices=CODECS)
    p.add_argument("--ffmpeg",type=Path,default=FF)
    p.add_argument("--expect",type=int,help="required total number of B scene directories")
    a=p.parse_args()
    if not a.ffmpeg.is_file():
        p.error("Provide --ffmpeg PATH or run with the camera notebook Python")
    start=time.monotonic()
    decoders=(a.decoder,) if a.decoder else CODECS
    issues={}
    summary=dict(check_sha256=filehash(Path(__file__)),ffmpeg_sha256=filehash(a.ffmpeg),
                 decoders=decoders,groups={},issues=issues)
    count=0
    def run(folder):
        try:
            return check_scene(folder,decoders,a.ffmpeg)
        except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        for group in a.groups:
            try:
                inputs=scenes(group)
                require(inputs,"no B receipt directories found")
            except ValueError as err:
                issues[group]=str(err)
                continue
            count+=len(inputs)
            totals=Counter()
            reports={}
            for folder,receipt in zip(inputs,pool.map(run,inputs)):
                label=folder.parent.name+"/"+folder.name
                if isinstance(receipt,str):
                    issues[group+"/"+label]=receipt
                else:
                    reports[label]=receipt
                    totals.update({k:receipt[k] for k in ("pictures","keys","last_bytes")})
            summary["groups"][group]=dict(scenes=len(inputs),passed=len(reports),**totals,reports=reports)
    if a.expect is not None and count!=a.expect:
        issues["total"]=f"expected {a.expect} B scenes, found {count}"
    summary.update(status="FAIL_OR_INCOMPLETE" if issues else "PASS",wall_s=round(time.monotonic()-start,3))
    print(json.dumps(summary,indent=2))
    return int(bool(issues))


if __name__=="__main__":
    raise SystemExit(main())
