"""Expand H's horizontal set, preserving 16-pixel alignment and the AXI protocol.
Apply to a private copy after the optional common Sol motion cost overlay.
"""
from pathlib import Path
import sys,hashlib
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
def one(s,old,new):
    if s.count(old)!=1:raise ValueError(f'expected exactly one {old!r}')
    return s.replace(old,new)
def stage(directory,n=15):
    p=Path(directory).resolve()
    if not p.is_relative_to(ROOT/'next'):raise ValueError('requires a private copy in fpv800/next')
    if n not in (11,15):raise ValueError('n = 11 or 15')
    base=ROOT/'H/build/map6/inputs'
    files={}
    for name in ['fpv_mv_syntax.sv','av1_cdf_bank.sv','av1_residual_tile.sv','motion_axi.sv','aligned_sad.sv','motion_cache.sv']:
        if not (p/name).is_file() or (p/name).is_symlink():raise ValueError(name)
        if name in ('fpv_mv_syntax.sv','av1_cdf_bank.sv','av1_residual_tile.sv'):
            if (p/name).read_bytes()!=(base/name).read_bytes():raise ValueError(f'unexpected version of {name}')
    # A single extra binary CDF. bit 4 in av1/common/entropymv.c uses 176*128.
    raw=(p/'av1_cdf_bank.sv').read_text()
    raw=one(raw,"10'd574: base_of = 9'd403;","10'd574: base_of = 9'd403;\n            10'd575: base_of = 9'd404;")
    raw=one(raw,"words[403] = 51'h2d0001e006000;","words[403] = 51'h2d0001e006000;\n        words[404] = 51'h0000000002800;")
    files['av1_cdf_bank.sv']=raw
    files['av1_residual_tile.sv']=one((p/'av1_residual_tile.sv').read_text(),"CDF_ADDR'(403)","CDF_ADDR'(404)")
    raw=(p/'fpv_mv_syntax.sv').read_text()
    for a,b in [
        ('signed [2:0] dv,dh;','signed [3:0] dv,dh;'),
        ('[1:0] count;','[2:0] count;'),
        ("2,6,8: col_of=3'sd1;", """2,6,8: col_of=3'sd1;
          9,11,13: col_of=-3'sd2;
          10,12,14: col_of=3'sd2;"""),
        ('3,5,6: row_of','3,5,6,11,12: row_of'),('4,7,8: row_of','4,7,8,13,14: row_of'),
        ('signed [2:0] diff=','signed [3:0] diff='),
        ("wire big=diff==3'sd2 || diff==-3'sd2;", """wire big=diff==4'sd2 || diff==-4'sd2;
    wire three=diff==4'sd3 || diff==-4'sd3;
    wire far_delta=three || diff==4'sd4 || diff==-4'sd4;"""),
        ('diff[2]','diff[3]'),('sym=big ? 4 : 3;','sym=far_delta ? 5 : big ? 4 : 3;'),
        ("OFFSET: begin addr=base+2+10'(count); sym=1; end","""// Luma-pixel differential of 48 or 64 is MV_CLASS_5.
          // Offset in integer bits is 01111 or 11111, sent LSB first.
          OFFSET: begin
              addr=count==4 ? 10'd575 : base+2+10'(count);
              sym=(count==4 && three) ? 0 : 1;
          end"""),
        ('count==(big ? 3 : 2)','count==(far_delta ? 4 : big ? 3 : 2)'),
        ('choice>8',f'choice>{n-1}')]:
        raw=one(raw,a,b)
    files['fpv_mv_syntax.sv']=raw
    raw=(p/'motion_cache.sv').read_text()
    extra='down_ok && rr_ok, down_ok && ll_ok, up_ok && rr_ok, up_ok && ll_ok,\n                         ' if n==15 else ''
    raw=one(raw,'wire [8:0] legal = {',f"""// The second horizontal neighbours are present in the same stripe.
    wire ll_ok = visible && x >= 2;
    wire rr_ok = visible && (small_frame ? x < 38 : x < 51);
    wire [{n-1}:0] legal = {{"""+extra+'rr_ok, ll_ok, ')
    raw=one(raw,'candidate < 9;',f'candidate < {n};')
    raw=one(raw,'wire up = choice == 3','wire up = choice == 11 || choice == 12 || choice == 3')
    raw=one(raw,'wire down = choice == 4','wire down = choice == 13 || choice == 14 || choice == 4')
    raw=one(raw,'wire [5:0] read_x = left ?',"""wire far_left = choice == 9 || choice == 11 || choice == 13;
    wire far_right = choice == 10 || choice == 12 || choice == 14;
    wire [5:0] read_x = far_left ? x-6'd2 : far_right ? x+6'd2 : left ?""")
    files['motion_cache.sv']=raw
    raw=(p/'aligned_sad.sv').read_text()
    raw=one(raw,'all 144 columns',f'all {n*16} columns')
    raw=one(raw,'All offsets are 16 luma samples.',f'IDs 9..{n-1} add aligned horizontal ±32.')
    for word in ('legal','mask'):raw=one(raw,'[8:0] '+word+';',f'[{n-1}:0] '+word+';') if word=='mask' else one(raw,'[8:0] '+word+',',f'[{n-1}:0] '+word+',')
    raw=one(raw,"legal | 9'd1",f"legal | {n}'d1")
    for word in ('ret_id','candidate'):raw=one(raw,word+'==8)',f'{word}=={n-1})')
    if 'sol_spatial' in raw:
        # XOR between equal or adjacent values is zero or one-hot. Any
        # multi-bit XOR means |dx| >= 2 and pays the large-delta premium.
        for a,b in [('[1:0] col_of','[2:0] col_of'),
            ('2,6,8: col_of=2;','2,6,8: col_of=2;\n          9,11,13: col_of=5;\n          10,12,14: col_of=6;'),
            ('3,5,6: row_of','3,5,6,11,12: row_of'),('4,7,8: row_of','4,7,8,13,14: row_of'),
            ('[1:0] dc=','[2:0] dc='),('dc==3','(dc==3 || dc>=5)'),('delta of 32 pixels','delta of at least 32 pixels')]:
            raw=one(raw,a,b)
    files['aligned_sad.sv']=raw
    for name,src in files.items():
        f=p/name
        if f.stat().st_nlink!=1:raise ValueError(f'requires a private copy of {name}')
    for name,src in files.items():
        (p/name).write_text(src)
        print(hashlib.sha256(src.encode()).hexdigest(),name)
if __name__=='__main__':stage(sys.argv[1],int(sys.argv[2]) if len(sys.argv)>2 else 15)
