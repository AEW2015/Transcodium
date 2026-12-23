"""Fine horizontal vectors with exact piecewise-constant chroma predictors.
The 17th beat now contains 4 U,V pairs, each representing a 2x8 chroma strip.
"""
from pathlib import Path
import hashlib,json,sys
from stage import ROOT,one
import fine
def stage(directory):
    p=Path(directory).resolve()
    if not p.is_relative_to(ROOT/'next'):raise ValueError('requires private staged RTL')
    expected=json.loads((ROOT/'next/cad/H/mix/candidate.json').read_text())['expected']
    for name in ('last_worker.sv','last_stream.sv','motion_cache.sv'):
        path=p/name
        assert not path.is_symlink() and path.stat().st_nlink==1
        assert hashlib.sha256(path.read_bytes()).hexdigest()==expected['inputs/'+name]
    fine.stage(p)
    files={}
    raw=(p/'motion_cache.sv').read_text()
    i=raw.index('    // For horizontal partial')
    j=raw.index('    wire [14:0] legal',i)
    raw=raw[:i]+"""    // Interleaved 2x8 chroma strips, four U,V pairs per reference
    // block. Only the horizontal sub-block vectors need any alignment.
    // Two 512x32 EBR slices fetch left, middle, right sequentially.
    wire [3:0] mid = 4'(base_slot) + 4'({sub[3],sub[1]});
    wire [2:0] center_slot = mid >= 6 ? 3'(mid-6) : 3'(mid);
    logic [2:0] lookup;
    logic [63:0] uv_pre, uv_left, uv_mid, uv_right, merged_uv;
    wire [5:0] look_x=lookup==0 ? x-6'd1 : lookup==1 ? x : x+6'd1;
    always_ff @(posedge clk) begin
        if (frame_reset) lookup<=7;
        else if (state==EDGE) lookup<=0;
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
            9:  merged_uv<={uv_mid[47:0],uv_left[63:48]};
            10: merged_uv<={uv_right[15:0],uv_mid[63:16]};
            11: merged_uv<={uv_mid[31:0],uv_left[63:32]};
            12: merged_uv<={uv_right[31:0],uv_mid[63:32]};
            13: merged_uv<={uv_mid[15:0],uv_left[63:16]};
            14: merged_uv<={uv_right[47:0],uv_mid[63:48]};
            default: merged_uv<=uv_mid;
        endcase
    end
    wire fine_l=left_ok;
    wire fine_r=right_ok;
    wire fine_r4=fine_r || (!small_frame && visible && x==52);
"""+raw[j:]
    raw=one(raw,'// replay at the column boundary. Always fetch chroma at the centre\n    // for these IDs, because both neighbouring chroma records agree.',
            '// replay at the column boundary. Substitute merged chroma for beat 16.')
    raw=one(raw,'logic cmd_valid, mem_valid, parity_valid;', 'logic cmd_valid, mem_valid, parity_valid;\n    logic cmd_uv,mem_uv,parity_uv;')
    raw=one(raw,'cmd_valid <= issue;',"""cmd_uv<=replay && beat==16 && selected>=9;
            mem_uv<=cmd_uv; parity_uv<=mem_uv;
            cmd_valid <= issue;""")
    raw=one(raw,'rd_data <= parity_q[row_q];',"rd_data <= parity_uv ? {64'd0,merged_uv} : parity_q[row_q];")
    raw=one(raw,'            if (store && (store_addr',"""            if (replay && selected>=9 && lookup<4) $fatal(1,"chroma lookup unfinished");
            if (store && (store_addr""")
    files['motion_cache.sv']=raw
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
    for name,src in files.items():
        (p/name).write_text(src)
        print(hashlib.sha256(src.encode()).hexdigest(),name)
if __name__=='__main__':stage(sys.argv[1])
