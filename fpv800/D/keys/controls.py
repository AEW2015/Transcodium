"""Exercise rejection paths on temporary copies and in-memory decoded data."""
from copy import deepcopy
from hashlib import sha256
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from inspect_av1 import CODECS,FF,HERE,ROOT,check_trace,decode,filehash,header_trace,last_words,require,seek_checks
from verify import PROFILE,SCHEDULES,inputs,write_json


def main():
    group,scene="boardD-repair","01"
    source=ROOT/"evidence"/group/PROFILE/scene
    keys=SCHEDULES[group]
    meta,rows,payload,packets,checks=inputs(source,group,scene,keys,30)
    trace=header_trace(FF,payload)
    check_trace(trace,packets,keys)
    errors={}
    def reject(label,test,expected):
        try:
            test()
        except ValueError as exc:
            require(expected in str(exc),f"{label} failed for unexpected reason: {exc}")
            errors[label]=str(exc)
            return
        raise AssertionError(f"accepted {label}")

    for i,field,wrong in ((11,"frame_type",1),(11,"base_q_idx",159),(11,"show_frame",0),
                          (11,"max_frame_width_minus_1",853),(10,"render_height_minus_1",511),
                          (10,"refresh_frame_flags",2),(10,"ref_frame_idx[6]",1)):
        modified=deepcopy(trace)
        modified[i]['fields'][field]=[wrong]
        reject(f"frame {i} {field}",lambda:check_trace(modified,packets,keys),field)
    corrupt=packets.copy()
    corrupt[11]=b'\x12\x01'+corrupt[11][2:]
    reject("bad delimiter",lambda:check_trace(trace,corrupt,keys),"OBU")

    with TemporaryDirectory(dir=HERE) as tmp:
        folder=Path(tmp)
        (folder/"stream.obu").write_bytes(payload)
        for field in ("key","frame_id","requests","read_bytes"):
            mutated=deepcopy(rows)
            mutated[11][field]=int(mutated[11][field])^1
            with (folder/"stream.csv").open("w") as f:
                writer=csv.DictWriter(f,fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(mutated)
            altered=dict(meta,trace_sha256=filehash(folder/"stream.csv"))
            (folder/"encode.json").write_text(json.dumps(altered))
            reject(f"altered {field}",lambda:inputs(folder,group,scene,keys,30),"frame 11")
    raw=decode(FF,CODECS[0],payload,30)
    last_words(raw,checks,CODECS[0])
    altered=checks.copy()
    altered[11]=f"{int(checks[11],16)^1:032x}"
    reject("wrong LAST check",lambda:last_words(raw,altered,CODECS[0]),"frame 11 LAST")
    altered=raw[:-1]+bytes([raw[-1]^1])
    reject("suffix last padding byte",lambda:seek_checks(FF,packets,keys,altered),"fresh start at key 11")
    result=dict(status="PASS",rejections=len(errors),errors=errors,group=group,scene=scene,
                script_sha256=filehash(Path(__file__)),input_sha256=sha256(payload).hexdigest())
    write_json("controls.json",result)
    print("PASS",len(errors),"negative controls")


if __name__=="__main__":
    main()
