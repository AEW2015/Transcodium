"""Optional 15 choices. Apply instead of stage.py to a fresh private copy.

Ordering is the 11 original IDs plus left4, right4, left8, right8.
This uses the same 272-byte record size but with four exact UV strips in
the last beat. The original one-UV-pair packer no longer suffices.
"""
from pathlib import Path
from hashlib import sha256
from improve.sol.stage import ROOT, HASH, patch, sub as one
import sys
BASE={**HASH,
    'last_stream.sv':'87c2e5bfe95caf99f2ebf1c5f3b4c9af1622746813a6cbc5a320f404fbeb2f7e',
    'last_worker.sv':'15319d0742141fd109cdd82c6e2e2430ccee500db3df8463911dde0146525566'}
def stage(directory):
    p=Path(directory).resolve()
    if ROOT/'improve' not in p.parents:raise ValueError('requires a private copy within fpv800/improve')
    d={}
    for name,stamp in BASE.items():
        f=p/name
        if f.is_symlink() or not f.is_file() or sha256(f.read_bytes()).hexdigest()!=stamp:
            raise ValueError(f'expected F/view or H/ready {name}')
        d[name]=f.read_text()
    files=patch(d)
    # Four horizontal sub-block vectors. Keep a pair of 512x32 EBRs
    # for strip lookup during search, as in next/terra/packed.py.
    s=files['motion_cache.sv']
    s=one(s,'    wire [10:0] legal = {rr_ok, ll_ok,',"""    // Four interleaved U,V pairs per block. Each is a 2x8 strip.
    wire [3:0] mid = 4'(base_slot) + 4'({sub[3],sub[1]});
    wire [2:0] center_slot = mid >= 6 ? 3'(mid-6) : 3'(mid);
    logic [2:0] lookup;
    logic [63:0] uv_pre, uv_left, uv_mid, uv_right, merged_uv;
    wire [5:0] look_x=lookup==0 && x!=0 ? x-6'd1 :
                      lookup==2 && x<(small_frame ? 39:55) ? x+6'd1 : x;
    always_ff @(posedge clk) begin
        if (frame_reset) lookup<=7;
        else if (state==START && start_ready && motion_enable) lookup<=0;
        else if (lookup<4) lookup<=lookup+1'b1;
    end
    for (genvar k=0;k<2;k++) begin : uv_slices
        (* ram_style="block", syn_ramstyle="block_ram" *) logic [31:0] uv_table[0:511];
        always_ff @(posedge clk) begin
            if (store && fill_beat==16)
                uv_table[{fill_slot,fill_pair,fill_odd}]<=ref_data[k*32+:32];
            if (lookup<3)
                uv_pre[k*32+:32]<=uv_table[{center_slot,look_x}];
        end
    end
    always_ff @(posedge clk) begin
        if (lookup==1) uv_left<=uv_pre;
        if (lookup==2) uv_mid<=uv_pre;
        if (lookup==3) uv_right<=uv_pre;
        case (selected)
            11: merged_uv<={uv_mid[47:0],uv_left[63:48]};
            12: merged_uv<={uv_right[15:0],uv_mid[63:16]};
            13: merged_uv<={uv_mid[31:0],uv_left[63:32]};
            14: merged_uv<={uv_right[31:0],uv_mid[63:32]};
            default: merged_uv<=uv_mid;
        endcase
    end
    wire right4_ok = right_ok || (!small_frame && visible && x==52);
    wire [14:0] legal = {right_ok, left_ok, right4_ok, left_ok,
                         rr_ok, ll_ok,""")
    for a,b in [('candidate < 11;', 'candidate < 15;'), ('logic [9:0] following;', 'logic [13:0] following;'),
                ('legal[10:1]','legal[14:1]'),('following[9:1]','following[13:1]'),
                ('wire [5:0] read_x = choice == 9',"""// Four-pixel segments. Carry or borrow selects the adjacent block.
    logic signed [3:0] offset4;
    always_comb case(choice)
        11: offset4=-4'sd1;
        12: offset4= 4'sd1;
        13: offset4=-4'sd2;
        14: offset4= 4'sd2;
        default: offset4=0;
    endcase
    wire [3:0] segment={2'b0,beat[3:2]}+(beat[4] ? 4'b0 : offset4);
    wire [4:0] read_beat={beat[4],segment[1:0],beat[1:0]};
    wire [5:0] read_x = choice == 9"""),
                ("left ? x-1'b1 : right ? x+1'b1 : x;", "(left || segment[3]) ? x-1'b1 : (right || segment[3:2]==1) ? x+1'b1 : x;"),
                ("word_addr(read_x[5:1],beat)", "word_addr(read_x[5:1],read_beat)"),
                ('logic cmd_valid, mem_valid, parity_valid;', 'logic cmd_valid, mem_valid, parity_valid;\n    logic cmd_uv,mem_uv,parity_uv;'),
                ('cmd_valid <= issue;',"""cmd_uv<=replay && beat==16 && selected>=11;
            mem_uv<=cmd_uv; parity_uv<=mem_uv;
            cmd_valid <= issue;"""),
                ('rd_data <= parity_q[row_q];',"rd_data <= parity_uv ? {64'd0,merged_uv} : parity_q[row_q];"),
                ('            if (store && (store_addr',"""            if (replay && selected>=11 && lookup<4) $fatal(1,"chroma lookup unfinished");
            if (store && (store_addr""")]:
        s=one(s,a,b)
    files['motion_cache.sv']=s
    coord="""    // Horizontal locations in four-luma-pixel units.
    function automatic logic signed [5:0] col_of(input [3:0] id);
        case(id)
          1,5,7: col_of=-6'sd4;
          2,6,8: col_of= 6'sd4;
          9:  col_of=-6'sd8;
          10: col_of= 6'sd8;
          11: col_of=-6'sd1;
          12: col_of= 6'sd1;
          13: col_of=-6'sd2;
          14: col_of= 6'sd2;
          default: col_of=0;
        endcase
    endfunction
"""
    s=files['fpv_mv_syntax.sv']
    a=s.index('    function automatic logic signed [3:0] col_of')
    b=s.index('    wire [3:0] first',a)
    s=s[:a]+coord+"""    function automatic logic signed [5:0] row_of(input [3:0] id);
        case(id)
          3,5,6: row_of=-6'sd4;
          4,7,8: row_of= 6'sd4;
          default: row_of=0;
        endcase
    endfunction
"""+s[b:]
    s=one(s,'signed [3:0] dv,dh;', 'signed [5:0] dv,dh;')
    a=s.index('    wire signed [3:0] diff')
    b=s.index('    wire [9:0] base=',a)
    s=s[:a]+"""    wire signed [5:0] diff=axis ? dh : dv;
    wire both=dh!=0 && dv!=0;
    wire [4:0] mag=diff[5] ? 5'(-diff) : 5'(diff);
    wire [3:0] mv_class=mag<=1 ? 1 : mag==2 ? 2 : mag<=4 ? 3 : mag<=8 ? 4 : 5;
    wire [4:0] offset_bits={mag[2:0],2'b00}-5'd1;
"""+s[b:]
    for a,b in [('diff[3]','diff[5]'),('sym=far_delta ? 5 : big ? 4 : 3;', 'sym=mv_class;'),
                ('Horizontal differences 48 and 64 use MV_CLASS_5.','Horizontal differences above 32 use MV_CLASS_5.'),
                ('Their integer offsets are 01111 and 11111, LSB first.', 'Transmit the low mv_class bits of (4*mag - 1), LSB first.'),
                ("sym=(count==4 && three) ? 0 : 1;", "sym={3'b0,offset_bits[count]};"),
                ('count==(far_delta ? 4 : big ? 3 : 2)',"4'(count)+4'd1==mv_class"),
                ('choice>10','choice>14')]:s=one(s,a,b)
    files['fpv_mv_syntax.sv']=s
    s=files['aligned_sad.sv']
    a=s.index('    // Gray-coded')
    b=s.index('    function automatic [1:0] row_of',a)
    s=s[:a]+coord+s[b:]
    a=s.index('        // XOR 7')
    b=s.index('        bits_q<=',a)
    s=s[:a]+"""        far_q<=dc > 6'sd8 || dc < -6'sd8;
"""+s[b:]
    for a,b in [('all 176 columns','all 240 columns'),
                ('left by 32, right by 32.', '±32 horizontally, ±4 horizontally, ±8 horizontally.'),
                ('[10:0] mask;', '[14:0] mask;'),('[10:0] legal,','[14:0] legal,'),
                ('candidate==10)','candidate==14)'),('ret_id==10)','ret_id==14)'),
                ("legal | 11'd1","legal | 15'd1"),
                ('+3 per axis >=32 pixels', '+3 per axis >16 pixels'),
                ('wire [2:0] dc=col_of(candidate)^col_of(pred);','wire signed [5:0] dc=col_of(candidate)-col_of(pred);'),
                ('(dc==3 || dc>=5)',"(dc > 6'sd4 || dc < -6'sd4)")]:s=one(s,a,b)
    files['aligned_sad.sv']=s
    raw=(p/'last_stream.sv').read_text()
    raw=one(raw,'logic [15:0] uv_in, uv_out;','''logic [63:0] uv_in,uv_out;
    logic [31:0] uv_samples,uv_updated;
    logic [8:0] u0,u1,v0,v1;
    logic [9:0] us,vs;
    // The luma computation hides the three-stage mean predictor. Only
    // quantization uses this mean. Reconstruction uses all four samples.
    always_ff @(posedge clk) begin
        u0<=9'(uv_in[7:0])+9'(uv_in[23:16]);
        u1<=9'(uv_in[39:32])+9'(uv_in[55:48]);
        v0<=9'(uv_in[15:8])+9'(uv_in[31:24]);
        v1<=9'(uv_in[47:40])+9'(uv_in[63:56]);
        us<=10'(u0)+10'(u1)+10'd2;
        vs<=10'(v0)+10'(v1)+10'd2;
        for (int k=0;k<4;k++)
            uv_samples[8*k+:8]<=plane==1 ? uv_in[16*k+:8] : uv_in[16*k+8+:8];
    end''')
    raw=one(raw,"{112'b0,uv_out}","{64'b0,uv_out}")
    raw=one(raw,'(plane == 1 ? uv_in[7:0] : uv_in[15:8])','(plane == 1 ? us[9:2] : vs[9:2])')
    raw=one(raw,'uv_in <= rd_data[15:0];','uv_in <= rd_data[63:0];')
    raw=one(raw,"""if (plane == 1) uv_out[7:0] <= bottom_sum[10:3];
                else uv_out[15:8] <= bottom_sum[10:3];""","""for(int k=0;k<4;k++) begin
                    if (plane==1) uv_out[16*k+:8]<=uv_updated[8*k+:8];
                    else uv_out[16*k+8+:8]<=uv_updated[8*k+:8];
                end""")
    raw=one(raw,'.chroma, .dc_pixel(worker_dc),','.chroma, .uv_samples, .uv_updated, .dc_pixel(worker_dc),')
    files['last_stream.sv']=raw
    raw=(p/'last_worker.sv').read_text()
    raw=one(raw,'    input logic [7:0] dc_pixel,','''    input logic [31:0] uv_samples,
    output logic [31:0] uv_updated,
    input logic [7:0] dc_pixel,''')
    raw=one(raw,'    assign level_valid = state == EMIT && !reset;',"""    // Use the same sign-extended DC residual for each chroma strip.
    // Clip separately to match AV1 inter reconstruction at both extremes.
    always_ff @(posedge clk) begin
        if (level_valid && level_ready && chroma)
            for (int k=0;k<4;k++)
                uv_updated[8*k+:8]<=add_clip(keep_uv ? 13'(uv_delta) : 13'sd0,
                    inter ? uv_samples[8*k+:8] : dc_pixel);
    end
    assign level_valid = state == EMIT && !reset;""")
    raw=one(raw,'// Each of the eight chroma edge pixels is the same reconstructed DC.',
                '// The edge sums are consumed as predictors only in all-intra key pictures.')
    files['last_worker.sv']=raw
    hashes={}
    for name,text in files.items():
        t=p/('.'+name+'.pending')
        with t.open('x') as w:w.write(text)
        t.replace(p/name)
        hashes[name]=sha256(text.encode()).hexdigest()
    return hashes
if __name__=='__main__':print(stage(sys.argv[1]))
