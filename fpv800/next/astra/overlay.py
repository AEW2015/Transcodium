"""Apply the same native 480p rate/retention experiments to copies of either map.

apply(path, name) for static synthesis. The sweeper is a private test interface.
"""
from pathlib import Path
MODES='bypass pending ramp stripe edge strong dc center edgepending edgeramp stripedge dcstripe dcstrong mid front edgecenter dcedge skipdc mild longedge'.split()

def change(s,a,b,n=1):
    if s.count(a)!=n:raise ValueError((a,s.count(a)))
    return s.replace(a,b)
def apply(path,variant):
    rtl=Path(path)
    runtime=variant=='runtime'
    original_stream=(rtl/'last_stream.sv').read_text()
    dyn=variant=='sweep'
    if not runtime and not dyn and variant not in MODES:raise ValueError(variant)
    if variant=='bypass':return
    s=(rtl/'last_stream.sv').read_text()
    w=(rtl/'last_worker.sv').read_text()
    def matches(*names):
        if not dyn:return "1'b1" if variant in names else "1'b0"
        return '('+' || '.join(f"aq_profile == 7'd{MODES.index(n)}" for n in names)+')'
    mode=("    wire [6:0] aq_profile = rate_tile_budget[19:13];\n" if dyn else "")
    if dyn:
        s=change(s,'>= rate_tile_budget ?',">= {7'd0,rate_tile_budget[12:0]} ?")
        w=change(w,'module last_worker #(', 'module last_worker #(')
        w=change(w,'    input logic inter, active_event, coarse,','    input logic [6:0] aq_profile,\n    input logic inter, active_event, coarse,')
        s=change(s,' worker (.coarse,',' worker (.aq_profile,.coarse,')
    mode+=f"""
    wire aq_enabled = sb_x_last == 5'd13 && sb_y_last == 5'd7 && step_q12 == 16'd7163;
    wire aq_pending = aq_enabled && {matches('pending','edgepending')};
    wire aq_ramp = aq_enabled && {matches('ramp','edgeramp')};
    wire aq_stripe = aq_enabled && {matches('stripe','stripedge','dcstripe')};
    wire aq_center = aq_enabled && {matches('center','edgecenter')};
    wire aq_front = aq_enabled && {matches('front')};
"""
    # Delay the estimate separately to avoid combining it with the feedback subtraction.
    s=change(s,'    assign rate_hint = rate_diagonal;',mode+"""
    // Estimate outstanding bytes in the two-slot block queue. At each
    // legal dispatch, at most one earlier block remains. Keep the newest
    // estimate and decrement it only while its slot is the sole head.
    logic [1:0] aq_queued;
    logic [7:0] aq_remaining;
    logic [6:0] aq_nonzero;
    logic [7:0] aq_present;
    logic aq_v1,aq_v2;
    logic [2:0] aq_lo,aq_hi;
    wire aq_sent = tile_valid && output_free && !failed;
    wire aq_commit = state == COMMIT;
    wire aq_launch = dispatch && queue_ready;
    wire aq_has_mv = !key && (|selected);
    logic aq_mv;
    always_ff @(posedge clk) begin
        aq_v1 <= coeff_valid && coeff_ready && !pipe_reset;
        aq_v2 <= aq_v1 && !pipe_reset;
        for (int n=0;n<8;n++) aq_present[n] <= |levels[n*18+:10];
        aq_lo <= 3'(aq_present[0])+3'(aq_present[1])+3'(aq_present[2])+3'(aq_present[3]);
        aq_hi <= 3'(aq_present[4])+3'(aq_present[5])+3'(aq_present[6])+3'(aq_present[7]);
        if (aq_launch) begin
            aq_nonzero <= 0;
            aq_mv <= aq_has_mv;
        end else if (aq_v2) aq_nonzero <= aq_nonzero+7'(aq_lo)+7'(aq_hi);
        if (pipe_reset || state == START_TILE) begin
            aq_queued <= 0;
            aq_remaining <= 0;
        end else begin
            case ({aq_commit,retire})
                2'b10: aq_queued <= aq_queued+1'b1;
                2'b01: aq_queued <= aq_queued-1'b1;
                default: ;
            endcase
            if (aq_commit) aq_remaining <= 8'(aq_nonzero)+8'(|aq_nonzero)+(aq_mv ? 8'd2 : 8'd0);
            else if (aq_queued == 1 && retire) aq_remaining <= 0;
            else if (aq_queued == 1 && aq_sent && aq_remaining != 0) aq_remaining <= aq_remaining-1'b1;
        end
    end
    logic [15:0] aq_projected;
    always_ff @(posedge clk) begin
        if (pipe_reset || state == START_TILE) aq_projected <= 0;
        else aq_projected <= actual+16'(aq_remaining)+16'(aq_sent);
    end
    wire [15:0] aq_spent = aq_pending ? aq_projected : actual;
    // Active blocks are x=0..53, y=0..29. 172 blocks are pure padding.
    wire aq_visible = block_x < 854 && block_y < 480;
    wire aq_middle = sb_x >= 2 && sb_x < 12 && sb_y >= 2 && sb_y < 6;
    logic [15:0] aq_step;
    always_comb begin
        aq_step = step_q12;
        if (aq_ramp) aq_step = 16'd7328;
        if (aq_stripe) aq_step = aq_visible ? 16'd7896 : 16'd256;
        if (aq_center) aq_step = aq_middle ? 16'd9216 : 16'd6023;
        if (aq_front) aq_step = sb_y < 4 ? 16'd7808 : 16'd6518;
    end
    assign rate_hint = rate_diagonal;""")
    s=change(s,"$signed({1'b0,actual,12'b0})","$signed({1'b0,aq_spent,12'b0})")
    s=change(s,"target + {12'd0,step_q12}","target + {12'd0,aq_step}")
    s=change(s,"|| {4'b0,actual} >=","|| {4'b0,aq_spent} >=")
    # All optional experiments keep qindex and the inverse reconstruction unchanged.
    edge=['edge','strong','edgepending','edgeramp','stripedge','dcstrong','edgecenter','dcedge','mild','longedge']
    flags=f"""
    wire aq_edge_mode = {matches(*edge)};
    wire aq_strong = {matches('strong','dcstrong')};
    wire aq_spare_dc = {matches('dc','dcstripe','dcstrong','dcedge','skipdc')};
    wire aq_extra_dc = {matches('skipdc')};
    wire aq_midband = {matches('mid')};
    wire aq_mild = {matches('mild')};
    wire aq_long = {matches('longedge')};
"""
    w=change(w,"    logic [3:0] rate_limit;",flags+"""
    // Sparse coherent contrast at each native block. Two left and two
    // right taps per row. The maximum signed excursion is 8,160.
    logic [8:0] aq_left,aq_right;
    logic [3:0] aq_row;
    logic aq_valid;
    logic signed [14:0] aq_dx,aq_dy;
    wire signed [14:0] aq_lr = $signed({6'b0,aq_right})-$signed({6'b0,aq_left});
    wire signed [14:0] aq_total = $signed({6'b0,aq_right})+$signed({6'b0,aq_left});
    logic aq_edge,aq_flat;
    always_ff @(posedge clk) begin
        aq_valid <= !reset && state == LOAD && row_valid && !chroma;
        aq_left <= 9'(pixels[8+:8])+9'(pixels[40+:8]);
        aq_right <= 9'(pixels[80+:8])+9'(pixels[112+:8]);
        aq_row <= load_y;
        if (aq_valid) begin
            aq_dx <= (aq_row==0 ? 15'sd0 : aq_dx) + aq_lr;
            aq_dy <= (aq_row==0 ? 15'sd0 : aq_dy) + (aq_row[3] ? aq_total : -aq_total);
        end
        aq_edge <= aq_dx >= 15'sd768 || aq_dx <= -15'sd768 || aq_dy >= 15'sd768 || aq_dy <= -15'sd768;
        aq_flat <= aq_dx < 15'sd192 && aq_dx > -15'sd192 && aq_dy < 15'sd192 && aq_dy > -15'sd192;
    end
    logic [3:0] rate_limit;""")
    w=change(w,"                COLUMN: begin", """                COLUMN: begin
                    if (aq_edge_mode && issue == 4 && rate_diagonal != 15) begin
                        if (aq_edge && rate_diagonal > 0)
                            rate_limit <= rate_diagonal - ((aq_strong && rate_diagonal>=2) ? 4'd2 : 4'd1);
                        else if (aq_flat && !aq_mild && rate_diagonal < 14)
                            rate_limit <= rate_diagonal+1'b1;
                    end""")
    w=change(w,'wire [9:0] strength_floor = dc_pos ? dc_floor : luma_floor;', '''wire [9:0] aq_dc = aq_spare_dc && inter && rate_limit!=15 ?
                dc_floor+(aq_extra_dc ? 10'd2 : 10'd1) : dc_floor;
            wire [9:0] aq_ac = aq_midband && level_diagonal <= 5 ?
                luma_floor - (luma_floor >> 2) : luma_floor;
            wire [9:0] strength_floor = dc_pos ? aq_dc : aq_ac;''')
    w=change(w,'(rate_limit <= 4 && level_diagonal == 8)','((rate_limit <= 4 || (aq_long && aq_edge)) && level_diagonal == 8)')
    if runtime:
        # Runtime frame ID bits 43..40, orthogonal to the motion cost code.
        # Bit 0: inter DC suppression, 1: coherent edges, 2: double edge
        # relief, 3: reallocate the slope toward the center.
        inp="    input logic [3:0] aq_mode,\n"
        lead="    input logic [3:0] selected,"
        s=change(original_stream,lead,inp+lead)
        s=change(s,' worker (.coarse,',' worker (.aq_mode,.coarse,')
        s=change(s,'    assign rate_hint = rate_diagonal;',"""
    logic [15:0] aq_step;
    always_ff @(posedge clk) begin
        if (aq_mode[3] && step_q12 == 16'd7163)
            aq_step <= sb_x >= 2 && sb_x < 12 && sb_y >= 2 && sb_y < 6 ? 16'd9216 : 16'd6023;
        else aq_step <= step_q12;
    end
    assign rate_hint = rate_diagonal;""")
        s=change(s,"target + {12'd0,step_q12}","target + {12'd0,aq_step}")
        port='    input logic inter, active_event, coarse,'
        w=change(w,port,inp+port)
        w=change(w,flags,"""
    wire aq_edge_mode = aq_mode[1];
    wire aq_strong = aq_mode[2];
    wire aq_spare_dc = aq_mode[0];
    wire aq_extra_dc = 1'b0;
    wire aq_midband = 1'b0;
    wire aq_mild = 1'b0;
    wire aq_long = 1'b0;
""")
        f=rtl/'fpv_last.sv'
        t=change(f.read_text(),lead,inp+lead)
        t=change(t,'last_stream encoder (.rate_hint,','last_stream encoder (.aq_mode,.rate_hint,')
        f.write_text(t)
        port=rtl/'ingress_pair.sv'
        text=change(port.read_text(),'fpv_last lane (.rate_hint,','fpv_last lane (.aq_mode(id[43:40]),.rate_hint,')
        port.write_text(text)
    (rtl/'last_stream.sv').write_text(s)
    (rtl/'last_worker.sv').write_text(w)

if __name__=='__main__':
    import sys
    apply(*sys.argv[1:])
