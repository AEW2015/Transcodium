#!/usr/bin/env python3
"""Wrap generated one-tile packets in the native Q80 headers and verify dav1d."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from oracle import HERE, q
from summarize import packet_size

sys.path.insert(0, str(HERE.parents[2]/"fixtures"))
import check

# Fixed sequence and frame headers in the single-tile hardware profile.
SEQ = bytes.fromhex("0a0b00000042abbfc3f0000020")
KEY = bytes.fromhex("120efe086f7fea00000020")
INTER = bytes.fromhex("38020000083bf821b82ffd4000000200")


def leb(value):
    data = bytearray()
    while value >= 128:
        data.append((value & 127) | 128)
        value >>= 7
    data.append(value)
    return bytes(data)


def packet(i, payload):
    frame = (INTER if i else KEY)+payload
    prefix = bytes.fromhex("1200")+(b"" if i else SEQ)+b"\x32"
    wrapped = prefix+leb(len(frame))+frame
    assert len(wrapped) == packet_size(i, len(payload))
    return wrapped


def verify(source, oracle, period=0):
    n, extra = divmod(source.stat().st_size, check.RAW)
    if not n or extra:
        raise ValueError("Expected an integral number of coded I420 frames")
    digest = check.read_i420(source, n)
    with TemporaryDirectory(dir=HERE) as tmp:
        work = Path(tmp)
        ref, ivf = work/"visible.i420", work/"candidate.ivf"
        q.HOST["crop_i420"](source, ref, 1920, 1080, 1920, 1088, n)
        subprocess.run([oracle, "80", "--fixed-tile", work, ref, "1088", str(n)],
                       check=True, stdout=subprocess.DEVNULL)
        sizes = []
        with ivf.open("wb") as out:
            out.write(check.IVF_HEADER.pack(b"DKIF",0,32,b"AV01",1920,1088,30,1,n,0))
            for i in range(n):
                data = packet(i % period if period else i, (work/f"tile-{i}-0.bin").read_bytes())
                sizes.append(len(data))
                out.write(check.IVF_FRAME.pack(len(data),i))
                out.write(data)
        out = check.validate_ivf(ivf,1920,1088,range(n),sizes,30,check.FFMPEG)
        with (work/"tile-recon.i420").open("rb") as decoded:
            for i, digest_i in enumerate(out.pop("picture_sha256")):
                if digest_i != check.sha(decoded.read(check.RAW)):
                    raise ValueError(f"Unexpected decoder pixels at frame {i}")
            if decoded.read(1):
                raise ValueError("Unexpected trailing reconstruction")
        out.pop("packet_sha256")
        out.update(source_sha256=digest,oracle_sha256=check.file_hash(oracle), matched_dav1d=n)
        return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sources", nargs="+", help="Padded 1920x1088 I420 paths or NAME=PATH")
    p.add_argument("--oracle", type=Path, help="Executable built with the same --period")
    p.add_argument("--period", type=int, default=0, help="Intra interval, 0 for initial intra only")
    args = p.parse_args()
    if args.period < 0:
        p.error("Invalid intra period")
    oracle = args.oracle or HERE / (f".oracle{args.period}" if args.period else ".oracle")
    results = {}
    for spec in args.sources:
        clip, _, source = spec.partition("=")
        raw = Path(source or clip)
        results[clip] = verify(raw, oracle.resolve(), args.period)
    print(json.dumps(results,indent=2,sort_keys=True))


if __name__ == "__main__":
    main()
