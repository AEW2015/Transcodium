"""Eleven aligned motion candidates for both F/view and H/ready.
Adapts the class-5 representation from next/terra/stage.py to a common,
registered selector. No new top-level interface, flags or frame traffic.
"""
from pathlib import Path
from hashlib import sha256
import sys
ROOT=Path(__file__).resolve().parents[2]
HASH={
    'motion_cache.sv':'208f2edefc0c97e0c85e44c037af706df374f992de05bfe4738fedd7efe0e9d9',
    'aligned_sad.sv':'c080f36bb210a50a64b8455341d930cac13de1a101b51ecaa33a9fbe08c3e6ac',
    'fpv_mv_syntax.sv':'7f98a4cc333fa3754d9a20f07c03d34967d79cfc6728ee736207b3a99d4ad32a',
    'av1_cdf_bank.sv':'7b1c5d69b07025a885a148675858d50860af1a754a1a9e50185b82e14c97f0ab',
    'av1_residual_tile.sv':'130497aa863468e4e4ebed15449bff945978389b89aca50870d2f81cd6ece73a',
}
def sub(s,old,new):
    if s.count(old)!=1:raise ValueError(f'expected one occurrence of {old!r}')
    return s.replace(old,new)
def patch(d):
    a=d['motion_cache.sv']
    for old,new in [
        ('wire [8:0] legal = {',"""// IDs 9,10 read the same stripe and require two full neighbours.
    // The terminal partial source column at x=53 may still choose left.
    wire ll_ok = visible && x >= 2;
    wire rr_ok = visible && (small_frame ? x < 38 : x < 51);
    wire [10:0] legal = {rr_ok, ll_ok, """),
        ('candidate < 9;', 'candidate < 11;'),
        ('    wire [3:0] choice = replay ? selected : (scan && legal[candidate] ? candidate : 0);',
         """    // Resolve legality before issuing the first read of each vector.
    // The command may stall while the earlier in-flight response is held.
    logic [9:0] following;
    logic [3:0] choice;"""),
        ('wire [5:0] read_x = left ?',"""wire [5:0] read_x = choice == 9 ? x-6'd2 : choice == 10 ? x+6'd2 :
                        left ?"""),
        ('            selected <= 0; baseline_sad <= 0;',"""            following <= 0; choice <= 0;
            selected <= 0; baseline_sad <= 0;"""),
        ('                START: begin',"""                START: begin
                    following <= legal[10:1]; choice <= 0;"""),
        ("                            beat <= 0; candidate <= candidate+1'b1;", """                            following <= {1'b0,following[9:1]};
                            choice <= following[0] ? candidate+4'd1 : 4'd0;
                            beat <= 0; candidate <= candidate+1'b1;"""),
        ('                        selected <= winner; baseline_sad <= base_cost;',"""                        choice <= winner;
                        selected <= winner; baseline_sad <= base_cost;"""),
        ('            if (store && (store_addr >= 476 || store_bank >= 12))',"""            if (issue && choice !== (replay ? selected : (scan && legal[candidate] ? candidate : 4'd0)))
                $fatal(1,"invalid registered vector selection");
            if (issue && (read_x > (small_frame ? 39 : 55)))
                $fatal(1,"horizontal read outside active stripe");
            if (store && (store_addr >= 476 || store_bank >= 12))""")]:
        a=sub(a,old,new)
    d['motion_cache.sv']=a
    a=d['aligned_sad.sv']
    for old,new in [
        ('all 144 columns','all 176 columns'),
        ('down-right. All offsets are 16 luma samples.','down-right, left by 32, right by 32.'),
        ('[8:0] legal,','[10:0] legal,'),('[8:0] mask;','[10:0] mask;'),
        ("legal | 9'd1","legal | 11'd1"),
        ('ret_id==8)','ret_id==10)'),('candidate==8)','candidate==10)'),
        ('function automatic [1:0] col_of',"""// Gray-coded horizontal positions from -2 to +2: 5,1,0,2,6.
    // Two or more set bits in their XOR means at least 32 pixels.
    function automatic [2:0] col_of"""),
        ('2,6,8: col_of=2;',"""2,6,8: col_of=2;
          9: col_of=5;
          10: col_of=6;"""),
        ('    // +3 per delta of 32 pixels, +1 without recent NEW, +1 for DRL).',
         """    // +3 per axis >=32 pixels, +2 for class 5, +1 without recent
    // NEW, +1 for DRL). Original 9x9 pair prices are unchanged."""),
        ('    wire [1:0] dc=',"""    logic far_q;
    wire [2:0] dc="""),
        ("        big_q<={1'b0,dc==3}+{1'b0,dr==3};",
         """        big_q<={1'b0,(dc==3 || dc>=5)}+{1'b0,dr==3};
        // XOR 7 denotes opposing one- and two-step vectors. Opposing
        // two-step vectors have XOR 3, and are exactly the pair 9/10.
        far_q<=dc==7 || (candidate>=9 && pred>=9 && candidate!=pred);"""),
        ("+ {4'd0,!near_new} + {4'd0,have_two};", "+ {4'd0,!near_new} + {4'd0,have_two} + {3'd0,far_q,1'b0};"),
        ('price <= 690*17','price <= 690*19')]:
        a=sub(a,old,new)
    d['aligned_sad.sv']=a
    a=d['fpv_mv_syntax.sv']
    for old,new in [
        ('signed [2:0] dv,dh;', 'signed [3:0] dv,dh;'),
        ('logic [1:0] count;', 'logic [2:0] count;'),
        ('signed [2:0] col_of','signed [3:0] col_of'),
        ("1,5,7: col_of=-3'sd1;","1,5,7: col_of=-4'sd1;"),
        ("2,6,8: col_of=3'sd1;","""2,6,8: col_of=4'sd1;
          9: col_of=-4'sd2;
          10: col_of=4'sd2;"""),
        ('signed [2:0] row_of','signed [3:0] row_of'),
        ("row_of=-3'sd1;","row_of=-4'sd1;"),("row_of=3'sd1;","row_of=4'sd1;"),
        ('signed [2:0] diff=', 'signed [3:0] diff='),
        ("wire big=diff==3'sd2 || diff==-3'sd2;", """wire big=diff==4'sd2 || diff==-4'sd2;
    wire three=diff==4'sd3 || diff==-4'sd3;
    wire far_delta=three || diff==4'sd4 || diff==-4'sd4;"""),
        ('diff[2]','diff[3]'),('sym=big ? 4 : 3;', 'sym=far_delta ? 5 : big ? 4 : 3;'),
        ("OFFSET: begin addr=base+2+10'(count); sym=1; end","""// Horizontal differences 48 and 64 use MV_CLASS_5.
          // Their integer offsets are 01111 and 11111, LSB first.
          OFFSET: begin
              addr=count==4 ? 10'd575 : base+2+10'(count);
              sym=(count==4 && three) ? 0 : 1;
          end"""),
        ('count==(big ? 3 : 2)', 'count==(far_delta ? 4 : big ? 3 : 2)'),
        ('choice>8','choice>10')]:
        a=sub(a,old,new)
    d['fpv_mv_syntax.sv']=a
    # Horizontal MV bit-4 binary CDF, inverse of 176*128 in Q15.
    a=d['av1_cdf_bank.sv']
    a=sub(a,"10'd574: base_of = 9'd403;","10'd574: base_of = 9'd403;\n            10'd575: base_of = 9'd404;")
    d['av1_cdf_bank.sv']=sub(a,"words[403] = 51'h2d0001e006000;","words[403] = 51'h2d0001e006000;\n        words[404] = 51'h0000000002800;")
    d['av1_residual_tile.sv']=sub(d['av1_residual_tile.sv'],"CDF_ADDR'(403)","CDF_ADDR'(404)")
    return d
def stage(directory):
    p=Path(directory).resolve()
    if ROOT/'improve' not in p.parents:raise ValueError('requires a private copy within fpv800/improve')
    d={}
    for name,stamp in HASH.items():
        f=p/name
        if f.is_symlink() or not f.is_file() or sha256(f.read_bytes()).hexdigest()!=stamp:
            raise ValueError(f'expected F/view or H/ready {name}')
        d[name]=f.read_text()
    hashes={}
    for name,text in patch(d).items():
        temp=p/('.'+name+'.pending')
        with temp.open('x') as w:w.write(text)
        temp.replace(p/name)
        hashes[name]=sha256(text.encode()).hexdigest()
    return hashes
if __name__=='__main__':
    for f,h in stage(sys.argv[1]).items():print(h,f)
