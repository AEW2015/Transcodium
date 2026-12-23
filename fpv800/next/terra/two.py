"""±2,4,8 horizontal search. Eight UV pairs, one per 1×8 chroma strip."""
from pathlib import Path
import sys,json,hashlib
from stage import ROOT,one
import packed
def stage(directory):
    p=Path(directory).resolve()
    if not p.is_relative_to(ROOT/'next'):raise ValueError('requires private staged copy')
    expected=json.loads((ROOT/'next/cad/H/mix/candidate.json').read_text())['expected']
    for name in ('av1_cdf_bank.sv','av1_residual_tile.sv'):
        path=p/name
        assert not path.is_symlink() and path.stat().st_nlink==1
        assert hashlib.sha256(path.read_bytes()).hexdigest()==expected['inputs/'+name]
    packed.stage(p)
    files={}
    # Only horizontal deltas can be as small as 2 luma pixels. For MV_CLASS_0
    # and abs(mvd)=16, the class-zero code is one and the fraction is three.
    # Inverted, packed CDF seeds from av1/common/entropymv.c.
    fp1=((32768-24128)<<36)|((32768-21248)<<15)|(32768-12288)
    raw=(p/'av1_cdf_bank.sv').read_text()
    raw=one(raw,"10'd574: base_of = 9'd403;","""10'd574: base_of = 9'd403;
            10'd575: base_of = 9'd404;
            10'd576: base_of = 9'd405;""")
    raw=one(raw,"words[403] = 51'h2d0001e006000;",f"""words[403] = 51'h2d0001e006000;
        words[404] = 51'h0000000001400;
        words[405] = 51'h{fp1:013x};""")
    files['av1_cdf_bank.sv']=raw
    files['av1_residual_tile.sv']=one((p/'av1_residual_tile.sv').read_text(),"CDF_ADDR'(403)","CDF_ADDR'(405)")
    raw=(p/'fpv_mv_syntax.sv').read_text()
    for a,b in [('4 luma pixels, 2 chroma pixels','2 luma pixels, 1 chroma pixel'),('signed [4:0]','signed [5:0]'),
        ("5'sd4","6'sd8"),("5'sd3","6'sd4"),("5'sd2","6'sd2"),("5'sd1","6'sd1"),
        ('4-pixel units, AV1 z = 32*d','2-pixel units, AV1 z = 16*d'),("diff[4]","diff[5]")]:
        assert a in raw;raw=raw.replace(a,b)
    for a,b in [("wire [3:0] mag=diff[5] ? 4'(-diff) : 4'(diff);","wire [4:0] mag=diff[5] ? 5'(-diff) : 5'(diff);"),
        ('mag<=1 ? 1 : mag==2 ? 2 : mag<=4 ? 3 : 4;','mag<=1 ? 0 : mag==2 ? 1 : mag<=4 ? 2 : mag<=8 ? 3 : 4;'),
        ("{mag[1:0],2'b00}","{mag[2:0],1'b0}"),
        ("OFFSET: begin addr=base+2+10'(count);","OFFSET: begin addr=mv_class==0 ? 10'd575 : base+2+10'(count);"),
        ('FRAC: begin addr=base+6;', "FRAC: begin addr=mv_class==0 ? 10'd576 : base+6;"),
        ("if (4'(count)+4'd1==mv_class)","if (mv_class==0 || 4'(count)+4'd1==mv_class)")]:
        raw=one(raw,a,b)
    files['fpv_mv_syntax.sv']=raw
    raw=(p/'aligned_sad.sv').read_text()
    for a,b in [('±4/8/12','±2/4/8'),('signed [4:0]','signed [5:0]'),
        ("5'sd4","6'sd8"),("5'sd3","6'sd4"),("5'sd2","6'sd2"),("5'sd1","6'sd1"),('20..32 pixels','18..32 pixels')]:
        assert a in raw;raw=raw.replace(a,b)
    files['aligned_sad.sv']=raw
    raw=(p/'motion_cache.sv').read_text()
    for a,b in [('Interleaved 2x8 chroma strips, four','Interleaved 1x8 chroma strips, eight'),
        ('Two 512x32 EBR slices','Four 512x32 EBR slices'),
        ('[63:0] uv_pre','[127:0] uv_pre'),('k<2;k++) begin : uv_slices','k<4;k++) begin : uv_slices'),
        ('{fine_r,fine_l,fine_r,fine_l,fine_r4,fine_l,','{fine_r,fine_l,fine_r4,fine_l,fine_r4,fine_l,'),
        ("{64'd0,merged_uv}","merged_uv")]:
        raw=one(raw,a,b)
    i=raw.index('            9:  merged_uv')
    j=raw.index('            default: merged_uv',i)
    lines=''
    for id,k in enumerate((1,-1,2,-2,4,-4),start=9):
        h=abs(k)*16
        if k>0:vals=f'uv_mid[{127-h}:0],uv_left[127:{128-h}]'
        else:vals=f'uv_right[{h-1}:0],uv_mid[127:{h}]'
        lines+=f'            {id}: merged_uv<={{'+vals+'};\n'
    raw=raw[:i]+lines+raw[j:]
    a=raw.index('    logic signed [3:0] quarter')
    b=raw.index('    wire [3:0] sy',a)
    raw=raw[:a]+"""    logic signed [4:0] unit;
    always_comb case(choice)
        9:unit=-5'sd1;
        10:unit=5'sd1;
        11:unit=-5'sd2;
        12:unit=5'sd2;
        13:unit=-5'sd4;
        14:unit=5'sd4;
        default:unit=0;
    endcase
    wire [4:0] segment={2'b0,beat[3:1]} + (beat[4] ? 5'b0 : unit);
    wire [4:0] read_beat={beat[4],segment[2:0],beat[0]};
    wire [5:0] read_x=(left || segment[4]) ? x-1'b1 :
                      (right || segment[4:3]==1) ? x+1'b1 : x;
"""+raw[b:]
    files['motion_cache.sv']=raw
    raw=(p/'last_stream.sv').read_text()
    i=raw.index('    logic [63:0] uv_in')
    j=raw.index('    logic [4:0] reads',i)
    raw=raw[:i]+"""    logic [127:0] uv_in,uv_out;
    logic [63:0] uv_samples,uv_updated;
    logic [8:0] upair[0:3],vpair[0:3];
    logic [9:0] ua,ub,va,vb;
    logic [10:0] us,vs;
    // Use rounded means to quantize the DC residual. Preserve every
    // underlying predictor sample separately when reconstructing.
    always_ff @(posedge clk) begin
        for(int k=0;k<4;k++) begin
            upair[k]<=9'(uv_in[32*k+:8])+9'(uv_in[32*k+16+:8]);
            vpair[k]<=9'(uv_in[32*k+8+:8])+9'(uv_in[32*k+24+:8]);
        end
        ua<=10'(upair[0])+10'(upair[1]);
        ub<=10'(upair[2])+10'(upair[3]);
        va<=10'(vpair[0])+10'(vpair[1]);
        vb<=10'(vpair[2])+10'(vpair[3]);
        us<=11'(ua)+11'(ub)+11'd4;
        vs<=11'(va)+11'(vb)+11'd4;
        for (int k=0;k<8;k++)
            uv_samples[8*k+:8]<=plane==1 ? uv_in[16*k+:8] : uv_in[16*k+8+:8];
    end
"""+raw[j:]
    for a,b in [("{64'b0,uv_out}","uv_out"),('us[9:2] : vs[9:2]','us[10:3] : vs[10:3]'),
        ('uv_in <= rd_data[63:0];','uv_in <= rd_data;'),
        ('for(int k=0;k<4;k++) begin\n                    if (plane==1)','for(int k=0;k<8;k++) begin\n                    if (plane==1)')]:
        raw=one(raw,a,b)
    files['last_stream.sv']=raw
    raw=(p/'last_worker.sv').read_text()
    for a,b in [('[31:0] uv_samples','[63:0] uv_samples'),('[31:0] uv_updated','[63:0] uv_updated'),
        ('for (int k=0;k<4;k++)\n                uv_updated','for (int k=0;k<8;k++)\n                uv_updated')]:raw=one(raw,a,b)
    files['last_worker.sv']=raw
    for name,src in files.items():
        (p/name).write_text(src);print(hashlib.sha256(src.encode()).hexdigest(),name)
if __name__=='__main__':stage(sys.argv[1])
