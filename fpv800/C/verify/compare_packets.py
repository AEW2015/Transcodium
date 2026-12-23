#!/usr/bin/env python3
"""Check whether the C requester simulation reproduces other schedules' packets.

Every comparison uses the same native input samples. Different bytes are
informational because encoder feedback depends on handshakes.
"""
import csv
from hashlib import sha256
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def packets(path,descriptors):
    out=[]
    with path.open("rb") as f:
        for desc in descriptors:
            size=int(desc["bytes"])
            packet=f.read(size)
            if size!=len(packet) or not packet.startswith(b"\x12\0"):
                raise ValueError(f"truncated stream {path}")
            out.append(packet)
    return out


def compare(name,group,frames):
    directory=ROOT/"evidence"/group/f"B-{name}"/"01"
    stream=directory/"stream.obu"
    trace=directory/"stream.csv"
    meta=json.loads((directory/"encode.json").read_text())
    assert sha256(stream.read_bytes()).hexdigest()==meta["obu_sha256"]
    assert sha256(trace.read_bytes()).hexdigest()==meta["trace_sha256"]
    native=(ROOT/"work"/frames[0]["source"]).read_bytes()
    assert sha256(native).hexdigest()==meta["native_sha256"]
    stride=meta["width"]*meta["height"]*3//2
    for i,row in enumerate(frames):
        assert int(row["index"])==i
        assert sha256(native[i*stride:(i+1)*stride]).hexdigest()==row["raw_sha256"]
    source=HERE/"build/capture"/name/"section-0.obu"
    crt=packets(source,frames)
    peer=packets(stream,rows(trace)[:len(frames)])
    if len(crt)!=len(peer):
        raise ValueError("incomplete reference")
    differences=[len(a)-len(b) for a,b in zip(crt,peer)]
    equal=sum(a==b for a,b in zip(crt,peer))
    return dict(profile=name,scene="01",start=meta["start"],pictures=len(crt),peer=group,
                same_packets=equal,same_prefix=int(crt==peer),simulated_C_bytes=sum(map(len,crt)),
                archived_B_bytes=sum(map(len,peer)),min_delta_bytes=min(differences),max_delta_bytes=max(differences),
                native_sha256=meta["native_sha256"],simulated_C_sha256=sha256(b"".join(crt)).hexdigest(),
                archived_B_prefix_sha256=sha256(b"".join(peer)).hexdigest())


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Run Python without optimization")
    entries=rows(HERE/"frames.csv")
    output=[]
    for name in sorted({r["case"] for r in entries if r["case"][0].isdigit()}):
        frames=[r for r in entries if r["case"]==name]
        groups=["extended","board-extended","confirm"] if name.endswith("p30") else ["alt","board"]
        for group in groups:
            output.append(compare(name,group,frames))
    with (HERE/"packet-schedules.csv").open("w") as f:
        writer=csv.DictWriter(f,fieldnames=list(output[0]))
        writer.writeheader()
        writer.writerows(output)
    for label,group_set in (("core",{"alt","extended"}),("board",{"board","board-extended"}),("confirm",{"confirm"})):
        subset=[r for r in output if r["peer"] in group_set]
        print(label,"identical packets",sum(r["same_packets"] for r in subset),"/",sum(r["pictures"] for r in subset),
              "identical prefixes",sum(r["same_prefix"] for r in subset),"/",len(subset))
