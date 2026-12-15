#!/usr/bin/env python3
"""Closed-loop Q80 refresh policy estimate, using native libaom and VMAF."""
import argparse
import csv
import json
import os
from pathlib import Path
import statistics as st
import subprocess
from tempfile import TemporaryDirectory

from quality import HERE, HOST, build, libaom_paths, one_tile_source
from hashlib import sha256

HEADER=["frame","ledger_cycles","nonzeros","scanned","ac_rows","mixed_y","mixed_u","mixed_v",
        "full_y","full_u","full_v"]


def inject(src):
    def splice(s, pattern, replacement):
        if s.count(pattern) != 1:
            raise ValueError("Unexpected one-tile libaom oracle")
        return s.replace(pattern,replacement)
    start="static void fixed_tile_picture("
    src=splice(src,start,(HERE/"refresh_model.c").read_text()+"\n"+start)
    start="    const int superblock_columns = tile_width / 64;"
    src=splice(src,start,start+"""
    Ledger ledger = {.full_key=atoi(getenv("FULL_KEY")), .frame=frame,
                     .min_credit=atoi(getenv("MIN_CREDIT")),
                     .budget=atoi(getenv("CLOCKS"))};""")
    call="            reconstruct_block(residual, temp, n, step, round, quant, levels, 2*(n-1));"
    src=splice(src,call,"""            int detail=choose_transform(&ledger,i,plane,residual,n);
"""+call)
    src=splice(src,"            coeff_tokens(&symbols, levels, n, 0);","""
            int token_count = coeff_tokens(&symbols, levels, n, 0);
            ledger.last_plane = plane == 2;
            retire_plane(&ledger,n,levels,detail,token_count);""")
    report="""    printf("LEDGER %d %d %d %d %d %d %d %d %d %d %d\\n",
        frame,ledger.cycles,ledger.nz,ledger.scan_positions,ledger.nonempty_rows,
        ledger.mixed[0],ledger.mixed[1],ledger.mixed[2],ledger.full[0],ledger.full[1],ledger.full[2]);
"""
    return splice(src,'    printf("AV1_FIXED_TILE_ORACLE ',report+'    printf("AV1_FIXED_TILE_ORACLE ')


def score(tmp,n,full,budget,floor):
    ref,dec=tmp/"visible.i420",tmp/"decoded.i420"
    print("Modeling",n,"frames, full_key =",full,flush=True)
    log=subprocess.check_output([tmp/"sweep","80","--fixed-tile",tmp,ref,"1088",str(n)],
                                text=True,env=dict(os.environ,FULL_KEY=str(int(full)),
                                                   MIN_CREDIT=str(floor),CLOCKS=str(budget)))
    rows=[dict(zip(HEADER,map(int,line.split()[1:]),strict=True))
          for line in log.splitlines() if line.startswith("LEDGER ")]
    assert len(rows)==n
    if dec.exists():
        dec.unlink()
    HOST["crop_i420"](tmp/"tile-recon.i420",dec,1920,1080,1920,1088,n)
    subprocess.run([HOST["find_vmaf"](),"-q","-r",ref,"-d",dec,"-w","1920","-h","1080",
                    "-p","420","-b","8","--threads","2","--json","--feature","psnr",
                    "--model","version=vmaf_v0.6.1","-o",tmp/"metrics.json"],check=True)
    metrics=json.loads((tmp/"metrics.json").read_text())["frames"]
    for i,(row,frame) in enumerate(zip(rows,metrics,strict=True)):
        assert row["frame"]==i
        size=(tmp/f"tile-{i}-0.bin").stat().st_size
        row.update(tile_bytes=size,vmaf=frame["metrics"]["vmaf"],psnr_y=frame["metrics"]["psnr_y"],
                   psnr_u=frame["metrics"]["psnr_cb"],psnr_v=frame["metrics"]["psnr_cr"],
                   # First frame includes conservative 1M clock replay priming.
                   estimated_cycles=row["ledger_cycles"]+(1000000 if not i else 0)+5*size)
    return rows


def summary(rows):
    vmaf=[r["vmaf"] for r in rows]
    count=len(rows)
    return dict(frames=count,mean_vmaf=round(st.mean(vmaf),3),p05_vmaf=round(sorted(vmaf)[(count-1)//20],3),
                mean_psnr_y=round(st.mean(r["psnr_y"] for r in rows),3),
                mean_psnr_u=round(st.mean(r["psnr_u"] for r in rows),3),
                mean_psnr_v=round(st.mean(r["psnr_v"] for r in rows),3),
                mean_cycles=round(st.mean(r["estimated_cycles"] for r in rows)),
                peak_cycles=max(r["estimated_cycles"] for r in rows),
                over_6250000=sum(r["estimated_cycles"]>6250000 for r in rows),
                mean_nonzeros=round(st.mean(r["nonzeros"] for r in rows)),
                full_y_pct=round(100*sum(r["full_y"] for r in rows)/(8160*count),2),
                full_uv_pct=round(100*sum(r["full_u"]+r["full_v"] for r in rows)/(16320*count),4),
                tile_mbps_30fps=round(sum(r["tile_bytes"] for r in rows)*240/count/1e6,3))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True,help="Padded 1920x1088 I420 file, at least two frames")
    p.add_argument("--clocks",type=int,default=595)
    p.add_argument("--carry-debt",action="store_true",help="carry up to 16,384 clocks of accumulated debt")
    p.add_argument("--out",type=Path)
    a=p.parse_args()
    floor=-16384 if a.carry_debt else 0
    if not a.out:
        a.out=HERE/("refresh-debt.json" if floor else "refresh.json")
    n=a.source.stat().st_size//3133440
    if n < 2 or a.source.stat().st_size != n * 3133440:
        p.error("Expected at least two whole padded 1920x1088 I420 frames")
    report=dict(scope="Approximate cycle ledger with exact libaom Q80 reconstruction and visible VMAF",
                source_sha256=HOST["file_hash"](a.source),model="vmaf_v0.6.1",clocks=a.clocks,
                credit_floor=floor,
                ledger_sha256=HOST["file_hash"](HERE/"refresh_model.c"),
                vmaf_version=subprocess.check_output([HOST["find_vmaf"](),"--version"],text=True,
                                                      stderr=subprocess.STDOUT).strip(),
                oracle_sha256=sha256(one_tile_source().encode()).hexdigest(),
                library_sha256=HOST["file_hash"](libaom_paths()[1]/"libaom.a"))
    with TemporaryDirectory(dir=HERE) as folder:
        tmp=Path(folder)
        build(tmp,inject)
        HOST["crop_i420"](a.source,tmp/"visible.i420",1920,1080,1920,1088,n)
        timeline=[]
        for full,name in ((False,"limited"),(True,"full_key")):
            rows=score(tmp,n,full,a.clocks,floor)
            report[name]=dict(overall=summary(rows),first=summary(rows[:1]),inter=summary(rows[1:]),
                              first_10=summary(rows[:10]),tail_90=summary(rows[-90:]),
                              first_frame_vmaf_90=next((r["frame"] for r in rows if r["vmaf"]>=90),None),
                              reconstruction_sha256=HOST["file_hash"](tmp/"tile-recon.i420"),
                              vmaf_by_30=[summary(rows[j:j+30])["mean_vmaf"] for j in range(0,n,30)])
            print(name,report[name],flush=True)
            timeline.extend(dict(mode=name,**r) for r in rows)
        with a.out.with_suffix(".csv").open("w",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=timeline[0].keys(),lineterminator="\n")
            writer.writeheader()
            writer.writerows(timeline)
        a.out.write_text(json.dumps(report,indent=2)+"\n")
