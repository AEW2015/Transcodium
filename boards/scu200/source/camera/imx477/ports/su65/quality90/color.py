"""Measure full-plane PSNR on visible pixels for saved raw and native AV1 pairs."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import sys
from statistics import fmean

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"fixtures"))
from check import RAW, FFMPEG, file_hash, require
from score_fpga_av1 import validate_manifest


def compare(manifest):
    info, raw, video, fps, _, _ = validate_manifest(manifest)
    digest = file_hash(raw)
    require(digest == info["reference_sha256"], "raw reference changed")
    require((info["coded_width"],info["coded_height"],info["visible_width"],info["visible_height"]) ==
            (1920,1088,1920,1080), "unexpected geometry")
    n = len(info["frames"])
    # Accumulate the squared pixel errors before the logarithm. Each
    # chroma plane contributes half as many samples along each dimension.
    planes = [(0,1920*1080), (1920*1088,960*540), (2400*1088,960*540)]
    sse = [0,0,0]
    luma = []
    command = [FFMPEG,"-nostdin","-v","error","-xerror","-threads","2","-c:v","libdav1d",
               "-i",video,"-fps_mode","passthrough","-pix_fmt","yuv420p","-f","rawvideo","-"]
    with raw.open("rb") as ref, subprocess.Popen(command,stdout=subprocess.PIPE) as dec:
        for i in range(n):
            a,b = ref.read(RAW),dec.stdout.read(RAW)
            require(len(a)==len(b)==RAW, f"frame {i} truncated")
            diff = np.subtract(np.frombuffer(a,np.uint8),np.frombuffer(b,np.uint8),dtype=np.int32)
            np.square(diff,out=diff)
            for index,(offset,size) in enumerate(planes):
                error = int(diff[offset:offset+size].sum(dtype=np.int64))
                sse[index] += error
                if index == 0:
                    luma.append(10*math.log10(255*255*size/error) if error else None)
        require(not ref.read(1) and not dec.stdout.read(1) and dec.wait()==0, "stream length mismatch")
    result = {}
    for name,(_,size),error in zip(("Y","Cb","Cr"),planes,sse):
        result[name] = 10*math.log10(255*255*size*n/error) if error else "lossless"
    # The whole-clip number above pools squared errors. Use individual dB
    # values for the time series so the start and end can be compared.
    def window(values):
        return fmean(values) if None not in values else "lossless frame present"

    return dict(frames=n,reference_sha256=digest,image_sha256=info["image_sha256"],
                ivf_sha256=file_hash(video),psnr_db=result,
                y_db=dict(first=luma[0],last=luma[-1],
                          minimum=min((v for v in luma if v is not None),default=None),
                          first_30_mean=window(luma[:30]),last_30_mean=window(luma[-30:]),
                          by_frame=luma))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("matched_replay", type=Path)
    parser.add_argument("live", type=Path)
    args = parser.parse_args()
    a,b = compare(args.control),compare(args.matched_replay)
    require(a["reference_sha256"]==b["reference_sha256"],"control and replay inputs differ")
    print(json.dumps(dict(visible=[1920,1080],control=a,matched_replay=b,live=compare(args.live)),indent=2))
