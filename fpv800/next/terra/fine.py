"""Conditional ±4/8/12-pixel horizontal motion. Apply to a private H mix clone."""
import sys,hashlib,json
from pathlib import Path
from stage import HERE,ROOT,one
def stage(directory):
    p=Path(directory).resolve()
    if not p.is_relative_to(ROOT/'next'):raise ValueError('use a private copy')
    files={}
    expected=json.loads((ROOT/'next/cad/H/mix/candidate.json').read_text())['expected']
    for name in ('motion_cache.sv','fpv_mv_syntax.sv','aligned_sad.sv'):
        path=p/name
        assert not path.is_symlink() and path.stat().st_nlink==1
        assert hashlib.sha256(path.read_bytes()).hexdigest()==expected['inputs/'+name]
    raw=(p/'motion_cache.sv').read_text()
    raw=one(raw,'FILL, START, SEARCH','FILL, EDGE, START, SEARCH')
    raw=one(raw,'wire [8:0] legal = {','''// For horizontal partial motion both decoded U and V fields must
    // remain flat over the entire 8x8 chroma predictor, including padding.
    // Save one equality bit at each adjacent horizontal boundary at refill.
    logic [15:0] uv_left;
    (* ram_style="distributed", syn_ramstyle="distributed" *) logic equal_uv[0:511];
    wire [3:0] mid = 4'(base_slot) + 4'({sub[3],sub[1]});
    wire [2:0] center_slot = mid >= 6 ? 3'(mid-6) : 3'(mid);
    logic equal_left, equal_right;
    always_ff @(posedge clk) begin
        if (store && fill_beat==16) begin
            uv_left<=ref_data[15:0];
            equal_uv[{fill_slot,fill_pair,fill_odd}]<=uv_left==ref_data[15:0];
        end
        if (state==EDGE) begin
            equal_left<=equal_uv[{center_slot,x}];
            equal_right<=equal_uv[{center_slot,x+6'd1}];
        end
    end
    wire fine_l=left_ok && equal_left;
    wire fine_r=right_ok && equal_right;
    wire fine_r4=fine_r || (!small_frame && visible && x==52 && equal_right);
    wire [14:0] legal = {fine_r,fine_l,fine_r,fine_l,fine_r4,fine_l, ''')
    raw=raw.replace('state <= START;','state <= EDGE;')
    raw=one(raw,'                START: begin','                EDGE: state <= START;\n                START: begin')
    raw=one(raw,'candidate < 9;','candidate < 15;')
    raw=one(raw,"wire [5:0] read_x = left ? x-1'b1 : right ? x+1'b1 : x;", """// Fine vectors are integer in both luma and chroma. Split the
    // replay at the column boundary. Always fetch chroma at the centre
    // for these IDs, because both neighbouring chroma records agree.
    logic signed [3:0] quarter;
    always_comb case(choice)
        9:quarter=-4'sd1;
        10:quarter=4'sd1;
        11:quarter=-4'sd2;
        12:quarter=4'sd2;
        13:quarter=-4'sd3;
        14:quarter=4'sd3;
        default:quarter=0;
    endcase
    wire [3:0] segment={2'b0,beat[3:2]} + (beat[4] ? 4'b0 : quarter);
    wire [4:0] read_beat={beat[4],segment[1:0],beat[1:0]};
    wire [5:0] read_x=(left || segment[3]) ? x-1'b1 :
                      (right || segment[3:2]==1) ? x+1'b1 : x;""")
    raw=one(raw,'word_addr(read_x[5:1],beat)','word_addr(read_x[5:1],read_beat)')
    files['motion_cache.sv']=raw
    raw=(p/'fpv_mv_syntax.sv').read_text()
    raw=one(raw,'signed [2:0] dv,dh;', 'signed [4:0] dv,dh;')
    a=raw.index('    function automatic logic signed [2:0] col_of')
    b=raw.index('    wire [3:0] first',a)
    raw=raw[:a]+"""    // Vector units here are 4 luma pixels, 2 chroma pixels.
    function automatic logic signed [4:0] col_of(input [3:0] id);
        case(id)
          1,5,7: col_of=-5'sd4;
          2,6,8: col_of= 5'sd4;
          9: col_of=-5'sd1;
          10: col_of=5'sd1;
          11: col_of=-5'sd2;
          12: col_of=5'sd2;
          13: col_of=-5'sd3;
          14: col_of=5'sd3;
          default: col_of=0;
        endcase
    endfunction
    function automatic logic signed [4:0] row_of(input [3:0] id);
        case(id)
          3,5,6: row_of=-5'sd4;
          4,7,8: row_of= 5'sd4;
          default: row_of=0;
        endcase
    endfunction
"""+raw[b:]
    raw=one(raw,'signed [2:0] diff=','signed [4:0] diff=')
    raw=one(raw,"wire big=diff==3'sd2 || diff==-3'sd2;","""// d in 4-pixel units, AV1 z = 32*d - 1. Low bits of (z>>3)
    // give the class offset. Fractional symbol is always 3.
    wire [3:0] mag=diff[4] ? 4'(-diff) : 4'(diff);
    wire [3:0] mv_class=mag<=1 ? 1 : mag==2 ? 2 : mag<=4 ? 3 : 4;
    wire [3:0] offset_bits={mag[1:0],2'b00}-4'd1;""")
    raw=one(raw,'diff[2]','diff[4]')
    raw=one(raw,'sym=big ? 4 : 3;','sym=mv_class;')
    raw=one(raw,"10'(count); sym=1;","10'(count); sym={3'b0,offset_bits[count]};")
    raw=one(raw,'count==(big ? 3 : 2)',"4'(count)+4'd1==mv_class")
    raw=one(raw,'choice>8','choice>14')
    files['fpv_mv_syntax.sv']=raw
    raw=(p/'aligned_sad.sv').read_text()
    for a,b in [('all 144 columns','all 240 columns'),('All offsets are 16 luma samples.','IDs 9..14 add horizontal ±4/8/12.'),
                ('[8:0] legal,','[14:0] legal,'),('[8:0] mask;','[14:0] mask;'),("legal | 9'd1","legal | 15'd1"),
                ('[1:0] col_of','signed [4:0] col_of'),
                ('1,5,7: col_of=1;', "1,5,7: col_of=-5'sd4;"),
                ('2,6,8: col_of=2;',"""2,6,8: col_of=5'sd4;
          9: col_of=-5'sd1;
          10:col_of=5'sd1;
          11:col_of=-5'sd2;
          12:col_of=5'sd2;
          13:col_of=-5'sd3;
          14:col_of=5'sd3;"""),
                ("wire [1:0] dc=col_of(candidate)^col_of(pred);","wire signed [4:0] dc=col_of(candidate)-col_of(pred);"),
                ("dc==3","(dc>5'sd4 || dc < -5'sd4)"),
                ('32 pixels','20..32 pixels'),('candidate==8)','candidate==14)'),('ret_id==8)','ret_id==14)')]:
        raw=one(raw,a,b)
    files['aligned_sad.sv']=raw
    for name,src in files.items():
        (p/name).write_text(src)
        print(hashlib.sha256(src.encode()).hexdigest(),name)
if __name__=='__main__':stage(sys.argv[1])
