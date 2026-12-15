#!/usr/bin/env python3
"""Offline low-frequency sweep on the pinned one-tile Q80 libaom model."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shlex
import subprocess
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
SOURCE = HERE.parents[4]
REFERENCE = SOURCE / "tests/prores_reference_oracle.c"
HOST = runpy.run_path(str(HERE.parents[2] / "host/score_fpga_av1.py"))
MODES={"full":(30,0),"mean_dc":(0,1),"exact_dc":(0,0),"first_ac":(1,0),
       "half":(1,2),"quarter":(1,3),"cosine":(1,4),
       "diagonal2":(2,0),"diagonal3":(3,0),"diagonal5":(5,0),
       "diagonal7":(7,0),"diagonal11":(11,0)}
# libaom stores the first horizontal coefficient at n, vertical at 1.
PATCH="""
    int estimate=atoi(getenv("ESTIMATE"));
    max_diagonal=atoi(getenv("LIMIT"));
    if (estimate) {
        int sum=0,h=0,v=0;
        int angle[16];
        for(int i=0;i<n;i++) {
            int m=i<n/2 ? i : n-1-i;
            int weight=estimate==2 ? 461 : (m<n/4 ? 640 : 256);
            angle[i]=(i<n/2 ? 1 : -1)*weight*(16/n);
            if(estimate==4) angle[i]=(int)roundf(1024.0f*8*sqrtf(2)/n*cosf(3.141592653589793*(2*i+1)/(2*n)));
        }
        for(int y=0;y<n;y++) for(int x=0;x<n;x++) {
            int value=residual[y*n+x];
            sum+=value; h+=value*angle[x]; v+=value*angle[y];
        }
        int mean=(sum+n*n/2)>>(n==16?8:6);
        int col=((mean*4*n*5793+4096)>>13);
        col=(col+n/8)>>(n==16?2:1);
        coeff[0]=n==16 ? (col*n*2896+2048)>>12 : (col*n*5793+4096)>>13;
        coeff[n]=(h+512)>>10;
        coeff[1]=(v+512)>>10;
    }
"""

def one_tile_source():
    """Specialize a copy of the checkout's fixed-mode C reference."""
    src = REFERENCE.read_text()
    for original, replacement in (
        ("const int split = full_picture ? 1024 : 64;", "const int split = picture_width;"),
        ("const int tile_count = argc == 8 ? atoi(argv[7]) : 2;", "const int tile_count = 1;"),
    ):
        if src.count(original) != 1:
            raise ValueError(f"Unexpected fixed-tile code in {REFERENCE} at {original}")
        src = src.replace(original, replacement)
    return src


def libaom_paths():
    paths = []
    for var, required in (("SCU200_LIBAOM_SOURCE", "av1/common/scan.h"),
                          ("SCU200_LIBAOM_BUILD", "libaom.a")):
        value = os.environ.get(var)
        if not value or not (Path(value) / required).is_file():
            raise SystemExit(f"Set {var} to the directory containing {required}")
        paths.append(Path(value).resolve())
    if not (paths[1] / "config/aom_dsp_rtcd.h").is_file():
        raise SystemExit("SCU200_LIBAOM_BUILD needs the matching generated config headers")
    return paths


def build(work, modify=None):
    source, build_dir = libaom_paths()
    src = one_tile_source()
    start = src.index("    av1_quantize_fp_no_qmatrix(", src.index("static void reconstruct_block"))
    (work / "sweep.c").write_text(modify(src) if modify else src[:start] + PATCH + src[start:])
    cmd = shlex.split(os.environ.get("CC", "cc"))
    cmd.extend(["-std=c11", "-O2", "-I", source, "-I", build_dir])
    if probe := os.environ.get("SCU200_LIBAOM_PROBE_INCLUDE"):
        cmd.extend(["-I", Path(probe).resolve()])
    subprocess.run(cmd + ["sweep.c", build_dir / "libaom.a", "-lm", "-pthread", "-o", "sweep"],
                   cwd=work, check=True, env=dict(os.environ, TMPDIR=str(work.resolve())))


def measure(work,source,count,name):
    limit,estimate=MODES[name]
    env=dict(os.environ,ESTIMATE=str(estimate),LIMIT=str(limit))
    ref=work/"visible.yuv"
    dec=work/"decoded.yuv"
    out=work/"tile-recon.i420"
    subprocess.run([work/"sweep","80","--fixed-tile",work,ref,"1088",str(count)],env=env,
                   check=True,stdout=subprocess.DEVNULL)
    digest=HOST["file_hash"](out)
    if dec.exists():
        dec.unlink()
    HOST["crop_i420"](out,dec,1920,1080,1920,1088,count)
    subprocess.run([HOST["find_vmaf"](),"-q","-r",ref,"-d",dec,"-w","1920","-h","1080",
                    "-p","420","-b","8","--threads","2","--json","--feature","psnr",
                    "--model","version=vmaf_v0.6.1","-o",work/"metrics.json"],check=True)
    metrics=json.loads((work/"metrics.json").read_text())["pooled_metrics"]
    result=dict(vmaf=metrics["vmaf"]["mean"],psnr_y=metrics["psnr_y"]["mean"],
                tile_bytes=[(work/f"tile-{i}-0.bin").stat().st_size for i in range(count)],
                recon_sha256=digest)
    print(name,result,flush=True)
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True,help="Padded 1920x1088 I420 file")
    p.add_argument("--out",type=Path)
    p.add_argument("--modes",nargs="+",choices=MODES.keys(),default=list(MODES))
    args=p.parse_args()
    n, rest = divmod(args.source.stat().st_size, 3133440)
    if not n or rest:
        p.error("Expected whole padded 1920x1088 I420 frames")
    data=dict(source_sha256=HOST["file_hash"](args.source),frames=n,model="vmaf_v0.6.1",
              scope="libaom single-tile Q80 reconstruction with visible crop",modes={})
    with TemporaryDirectory(dir=HERE) as tmp:
        work=Path(tmp)
        build(work)
        HOST["crop_i420"](args.source,work/"visible.yuv",1920,1080,1920,1088,n)
        for mode in args.modes:
            data["modes"][mode]=measure(work,args.source,n,mode)
    if args.out:
        args.out.write_text(json.dumps(data,indent=2)+"\n")
