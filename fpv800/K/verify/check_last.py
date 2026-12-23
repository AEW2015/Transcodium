#!/usr/bin/env python3
"""Verify K's recorded LAST checks using both uncropped AV1 decoders.

Read-only replay. Pass evidence group names or paths to groups, profiles or
individual scenes. The per-picture hardware field is a 128-bit rolling check
over accepted LAST writes. It is not a cryptographic digest or a RAM readback.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import ctypes as ct
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/"review"))
from last import Repack, CODECS, FF, EVIDENCE, filehash, require

LIB=HERE/"build/libcheck.so"
FAST=None
if LIB.is_file() and sys.byteorder=="little":
    FAST=ct.CDLL(str(LIB)).check128
    FAST.argtypes=[ct.c_void_p,ct.c_size_t,ct.c_void_p]
    FAST.restype=None


def scalar(raw):
    """Wire order, 16-byte little-endian words, reset to zero per frame."""
    data=memoryview(raw).cast("B")
    require(len(data)%16==0,"incomplete reference beat")
    value=0
    for start in range(0,len(data),16):
        value=((value<<1)&((1<<128)-1))^(0x87 if value>>127 else 0)
        value^=int.from_bytes(data[start:start+16],"little")
    return f"{value:032x}"


def check128(records):
    if FAST is None:
        return scalar(records)
    require(records.flags.c_contiguous and records.nbytes%16==0,"invalid record buffer")
    out=ct.create_string_buffer(16)
    FAST(records.ctypes.data,records.nbytes//16,ct.addressof(out))
    return f"{int.from_bytes(out.raw,'little'):032x}"


def decode(stream,w,h,checks,codec,ff=FF,reference=None):
    """Reconstruct coded pixels, including edge padding, from the AV1 bitstream.

    An optional list of files supplies actual simulation write beats for an
    additional byte-for-byte check. Physical captures expose only the check.
    """
    packer=Repack(w,h)
    cmd=[str(ff),"-hide_banner","-nostdin","-v","error","-xerror","-threads","1",
         "-filter_threads","1","-c:v",codec,"-f","obu","-i",str(stream),
         "-fps_mode","passthrough","-pix_fmt","yuv420p","-threads","1","-f","rawvideo","-"]
    digest=sha256()
    record_digest=sha256()
    if reference is not None:
        require(len(reference)==len(checks),"simulation reference count mismatch")
    with subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
        try:
            for j,expected in enumerate(checks):
                n=proc.stdout.readinto(packer.raw)
                require(n==len(packer.raw),f"{codec} frame {j} incomplete, {n} bytes")
                try:
                    # Populates all 272 bytes of every record and checks chroma.
                    record_digest.update(bytes.fromhex(packer.digest()))
                except ValueError as err:
                    raise ValueError(f"{codec} frame {j} {err}") from err
                actual=check128(packer.records)
                require(actual==expected,f"{codec} frame {j} LAST check mismatch, decoded {actual}, returned {expected}")
                if reference is not None:
                    require(reference[j].read_bytes()==packer.records.tobytes(),
                            f"{codec} frame {j} simulated LAST writes differ")
                digest.update(packer.raw)
            require(not proc.stdout.read(1),f"{codec} extra decoded data")
            rc=proc.wait(timeout=10)
            require(rc==0,f"{codec} exit {rc}")
        except Exception as err:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            detail=proc.stderr.read(1024).decode(errors="replace").strip()
            if detail:
                raise ValueError(f"{err} ({detail})") from err
            raise
    return digest.hexdigest(),record_digest.hexdigest()


def validate(stream,w,h,checks,decoders=CODECS,ff=FF,reference=None):
    require(checks and decoders,"empty validation")
    hashes=[decode(stream,w,h,checks,codec,ff,reference) for codec in decoders]
    require(len(set(hashes))==1,"uncropped decoder outputs differ")
    cw,ch=(w+63)//64*64,(h+63)//64*64
    return dict(pictures=len(checks),coded_width=cw,coded_height=ch,
                last_bytes=len(checks)*cw*ch//256*272,decoded_sha256=hashes[0][0],
                frame_record_hashes_sha256=hashes[0][1],obu_sha256=filehash(stream))


def check_scene(directory,decoders=CODECS,ff=FF):
    directory=Path(directory)
    meta=json.loads((directory/"encode.json").read_text())
    require(meta["arch"]=="K","requires K LPDDR4 LAST")
    w,h,fps=meta["width"],meta["height"],meta["fps"]
    require((w,h) in ((640,360),(854,480),(960,540),(1280,720),(1920,1080)),"unsupported visible geometry")
    require(fps in (30,24,20,15),"unsupported fps")
    require(directory.name==meta["scene"] and directory.parent.name==f"K-{h}p{fps}",
            "receipt path differs from recorded scene or profile")
    source_id=17 if meta["scene"]=="cam" else int(meta["scene"])
    table,stream=directory/"stream.csv",directory/"stream.obu"
    require(filehash(table)==meta["trace_sha256"],"stream.csv digest mismatch")
    require(filehash(stream)==meta["obu_sha256"],"stream.obu digest mismatch")
    with table.open() as f:
        rows=list(csv.DictReader(f))
    require(len(rows)==len(meta["source_frames"])>0,"frame count mismatch")
    checks=[]
    with stream.open("rb") as data:
        for i,row in enumerate(rows):
            require(int(row["frame"])==i,"frame order mismatch")
            key=int(row["key"])
            group=directory.parent.parent.name
            schedule=[0,11,14] if group.endswith('-repair') else [0,30,45,75] if group.endswith('-cut') else range(0,len(rows),fps)
            require(key==int(i in schedule),f"frame {i} unexpected key cadence")
            profile=(360,480,540,720,1080).index(h)+8*(30,24,20,15).index(fps)+32*key
            fid=int(row["frame_id"])
            code=int(group.split('-mv')[1]) if '-mv' in group else 0
            require(meta.get("gain_code",0)==code,"motion setting mismatch")
            code=int(group.split('-mv')[1]) if '-mv' in group else 0
            require(meta.get("gain_code",0)==code,"motion setting mismatch")
            code=int(group.split('-mv')[1]) if '-mv' in group else 0
            require(meta.get("gain_code",0)==code,"motion setting mismatch")
            require(fid==((profile<<56)|(code<<48)|(code<<48)|(code<<48)|(source_id<<24)|i),f"frame {i} profile, source or index")
            require(int(row["requests"])==1 and int(row["q"])==160,f"frame {i} request count or Q")
            require(int(row["write_bytes"])==int(row["read_bytes"])==0,f"frame {i} PCIe reference transfer")
            n=int(row["bytes"])
            require(3<n<=8300,f"frame {i} bad packet length")
            packet=data.read(n)
            require(len(packet)==n and packet[:3]==(b"\x12\0\x0a" if key else b"\x12\0\x32"),
                    f"frame {i} incorrect OBU boundaries")
            value=row.get("last_check128","")
            require(re.fullmatch("[0-9a-f]{32}",value or ""),f"frame {i} invalid LAST check")
            checks.append(value)
        require(not data.read(1),"extra packet bytes")
    output=validate(stream,w,h,checks,decoders,ff)
    require(output["obu_sha256"]==meta["obu_sha256"],"OBU changed while decoding")
    output.update(keys=sum(int(row["key"]) for row in rows),trace_sha256=meta["trace_sha256"])
    return output


def scenes(group):
    root=Path(group)
    if not root.is_dir():
        root=EVIDENCE/group
    require(root.is_dir(),f"missing input directory {root}")
    return sorted({p.parent for pattern in ("encode.json","*/encode.json","K-*/*/encode.json")
                   for p in root.glob(pattern) if p.parent.parent.name.startswith("K-")})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("groups",nargs="+")
    parser.add_argument("-j","--jobs",type=int,default=2)
    parser.add_argument("--decoder",choices=CODECS)
    parser.add_argument("--ffmpeg",type=Path,default=FF)
    parser.add_argument("--expect",type=int,help="required number of unique K scene directories")
    args=parser.parse_args()
    if not args.ffmpeg.is_file() or args.jobs<1:
        parser.error("Run with camera notebook Python or provide --ffmpeg PATH and a positive -j")
    start=time.monotonic()
    decoders=(args.decoder,) if args.decoder else CODECS
    issues={}
    summary=dict(check_sha256=filehash(Path(__file__)),ffmpeg_sha256=filehash(args.ffmpeg),
                 repack_sha256=filehash(ROOT/"review/last.py"),
                 lib_sha256=filehash(LIB) if FAST else None,decoders=decoders,groups={},issues=issues)
    seen=set()
    def run(folder):
        try:
            return check_scene(folder,decoders,args.ffmpeg)
        except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for group in args.groups:
            try:
                inputs=scenes(group)
                require(inputs,"no K receipt directories found")
                unique={p.resolve() for p in inputs}
                require(len(unique)==len(inputs) and not seen&unique,"duplicate K receipt directory")
                seen.update(unique)
            except ValueError as err:
                issues[group]=str(err)
                continue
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
    if args.expect is not None and len(seen)!=args.expect:
        issues["total"]=f"expected {args.expect} K scenes, found {len(seen)}"
    summary.update(status="FAIL_OR_INCOMPLETE" if issues else "PASS",wall_s=round(time.monotonic()-start,3))
    print(json.dumps(summary,indent=2))
    return int(bool(issues))


if __name__=="__main__":
    raise SystemExit(main())
