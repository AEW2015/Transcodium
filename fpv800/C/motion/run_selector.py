"""Test the standalone 9-candidate RTL against the exhaustive software sweep."""
import csv
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess

from measure import HERE, decode, sha, write

binary=HERE/"build/selector/Valigned_sad"
table=HERE/"frames.csv"
out=HERE/"build/selector/results.csv"
log=out.with_suffix(".log")
with table.open() as f:
    data={(r["scene"],int(r["frame"]),r["mode"]):r for r in csv.DictReader(f)}
cases=[(f"{i:02d}",f) for i in range(1,17) for f in range(1,30)]
with out.open("wb") as output,log.open("wb") as status:
    with subprocess.Popen([binary],stdin=subprocess.PIPE,stdout=output,stderr=status) as proc:
        proc.stdin.write(struct.pack("<I",len(cases)))
        prev=None
        for scene,n in cases:
            if scene!=prev:
                _,current,prior=decode(scene)
                prev=scene
            origin=data[scene,n,"fixed"]
            expected=data[scene,n,"aligned16"]
            fields=[int(origin["sad"])]+[int(expected[k]) for k in
                  ("sad","gated_sad","win_blocks","clear_blocks","legal_candidates")]
            proc.stdin.write(struct.pack("<6I",*fields))
            proc.stdin.write(memoryview(current[n]).cast("B"))
            proc.stdin.write(memoryview(prior[n-1]).cast("B"))
        proc.stdin.close()
        if proc.wait(): raise RuntimeError(log.read_text())
result=re.fullmatch(r"PASS (.+)",log.read_text().strip())
if not result: raise RuntimeError(log.read_text())
stats={k:int(v) for k,v in (word.split("=") for word in result[1].split())}
with out.open() as f: rows=list(csv.DictReader(f))
assert len(rows)==stats["frames"]==len(cases)
checked=[]
for i,(row,(scene,n)) in enumerate(zip(rows,cases,strict=True)):
    assert int(row.pop("frame"))==i
    checked.append(dict(scene=scene,frame=n,**row))
stats.update(scope="Independent Verilator selector only, no AV1 motion coding, no synthesis or board run",
             oracle_sha256=sha(table),rtl_sha256=sha(HERE/"aligned_sad.sv"),
             testbench_sha256=sha(HERE/"test_selector.cpp"),binary_sha256=sha(binary))
write("selector.csv",checked)
(HERE/"selector.json").write_text(json.dumps(stats,indent=2)+"\n")
print(stats)
