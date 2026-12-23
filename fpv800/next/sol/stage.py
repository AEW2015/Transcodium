"""Overlay the F or H staged RTL copy with the Sol priced motion search."""
import hashlib,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]

def one(src, a,b):
    if src.count(a)!=1:raise ValueError(f'expected one {a!r} in source')
    return src.replace(a,b)
def stage(directory):
    p=Path(directory).resolve()
    if not p.is_relative_to(ROOT/'next'): raise ValueError('use a private staged copy within fpv800/next')
    use_axi=(p/'motion_axi.sv').exists()
    bridge='motion_axi.sv' if use_axi else 'motion_last.sv'
    base=ROOT/('H/build/map6/inputs' if use_axi else 'F/build/map/inputs')
    for name in ['aligned_sad.sv','motion_cache.sv','fpv_mv_syntax.sv',bridge]:
        if (base/name).read_bytes()!=(p/name).read_bytes():raise ValueError(f'unexpected {name} or already patched')
    ports='    input logic [3:0] cost_code, rate_hint,\n'
    raw=(p/bridge).read_text()
    if use_axi:
        raw=one(raw,'    input  logic [7:0] min_gain_per_sample,',ports+'    input  logic [7:0] min_gain_per_sample,')
    else:
        raw=one(raw,'    input logic [7:0] min_gain_per_sample,',ports+'    input logic [7:0] min_gain_per_sample,')
    files={bridge:one(raw,'.min_gain_per_sample,','.min_gain_per_sample, .cost_code, .rate_hint,')}
    raw=(p/'ingress_pair.sv').read_text()
    files['ingress_pair.sv']=one(raw,'.min_gain_per_sample(gain),','.min_gain_per_sample(gain),.cost_code(id[47:44]),.rate_hint,')
    raw=(p/'motion_cache.sv').read_text()
    raw=one(raw,'    input logic [7:0] min_gain_per_sample,',ports+'    input logic [7:0] min_gain_per_sample,')
    files['motion_cache.sv']=one(raw,'        .visible_cols(cols),','        .cost_code, .rate_hint, .x, .y({1\'b0,y}), .cols(small_frame ? 6\'d40 : 6\'d56),\n        .visible_cols(cols),')
    files['aligned_sad.sv']=(HERE/'aligned_sad.sv').read_text()
    for name,src in files.items():
        (p/name).write_text(src)
        print(hashlib.sha256(src.encode()).hexdigest(),name)
if __name__=='__main__':stage(sys.argv[1])
