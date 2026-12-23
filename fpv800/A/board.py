"""Generate the LPC7 board variant. Unsplit frame ioctl only."""
from stage import here,rtl,sub,stage
from encode import budget_for
SHAPES=((640,360),(854,480),(960,540),(1280,720),(1920,1080))
FPS=(30,24,20,15)

def stage_board():
    stage()
    route=rtl.parent/'fpga/route.sh'
    route.write_text(route.read_text().replace('timing -sethld', 'timing -dump_cdc -dump_uncovered -sethld').replace('-rpt routed.twr routed.udb','-rpt routed.twr routed.udb 2>&1 | tee "$out/timing.log"'))
    # Keep all 24480 read transactions. The trailing transport words stop
    # at ingress and never enter the codec. Hold certification until drained.
    p=rtl/'ingress_pair.sv'
    s=p.read_text()
    a=s.index('    wire is_pad =')
    b=s.index('    wire source_valid',a)
    setup="""    logic [12:0] block_limit;
    wire is_pad = block_index >= block_limit;
    always_ff @(posedge clk) if(start) begin
        case(frame_id[58:56])
"""
    for i,(w,h) in enumerate(SHAPES):
        n=((w+63)//64)*((h+63)//64)*16
        setup+=f"            3'd{i}: block_limit <= 13'd{n};\n"
    setup+='''            default: block_limit <= 0;
        endcase
    end
'''
    p.write_text(s[:a]+setup+s[b:])
    sub('ingress_pair', [("pixel_valid <= 1;","pixel_valid <= !is_pad;"),
        ('if (frame_mode != HOST) bad <= 1;', "if (frame_mode != HOST || frame_id[63:61] != 0 || frame_id[58:56] > 4 || capture_ticks[1:0] != 0) bad <= 1;")])
    p=rtl/'stream_pair.sv'
    s=p.read_text().split('    wire [3:0] coarse;')[0]
    s+="""
    wire [3:0] in_ready;
    wire good, valid, first, last, key, abort_tile;
    wire [7:0] payload;
    logic [4:0] end_x,end_y;
    logic [12:0] blocks;
    logic [19:0] budget;
    logic [15:0] rate_step;
    wire retired = byte_valid && byte_last && byte_ready;
    always_ff @(posedge clk) begin
        case (source_frame_id[60:56])
"""
    for k,fps in enumerate(FPS):
        for i,(w,h) in enumerate(SHAPES):
            x,y=(w-1)//64,(h-1)//64
            n=(x+1)*(y+1)*16
            budget=budget_for(fps)
            step=(budget*1024+n//2)//n
            s+=f"            5'd{8*k+i}: begin end_x<=5'd{x}; end_y<=5'd{y}; blocks<=13'd{n}; budget<=20'd{budget}; rate_step<=16'd{step}; end\n"
    s+="""
            default: begin end_x<=0; end_y<=0; blocks<=0; budget<=0; rate_step<=0; end
        endcase
    end
    // Begin the tile at the first valid input. The descriptor has by then
    // been stable for one rising edge. Hold off the next tile until retirement.
    logic running;
    always_ff @(posedge clk)
        if (reset || retired) running <= 0;
        else if (pixel_valid) running <= 1;
    assign capture_open = !reset && !error;
    assign pilot_valid = 0;
    assign pilot_last = 0;
    assign pilot_byte = 0;
    assign pilot_q = 0;
    fpv_a lane (
        .clk,.reset(reset || !running),.coarse(1'b1),
        .sb_end_x(end_x),.sb_end_y(end_y),.blocks,.budget,.rate_step,
        .pixel_valid,.pixel_ready,.pixel_plane,.pixel_x,.pixel_y,.pixel_data,
        .source_valid,.source_good,.source_ready,
        .byte_valid(valid),.byte_first(first),.byte_last(last),.byte_abort(abort_tile),
        .byte_data(payload),.byte_ready(in_ready[0]),.byte_key(key)
    );
    quad_mux mux (
        .clk,.reset,.present(4'b0001),.skip_pilot(1'b0),
        .frame_id(source_frame_id),.capture_ticks(source_capture_ticks),
        .in_valid({3'b0,valid}),.in_first({3'b0,first}),
        .in_last({3'b0,last}),.in_key({3'b0,key}),.in_abort({3'b0,abort_tile}),
        .in_data({24'b0,payload}),.in_ready,
        .byte_data,.byte_valid,.byte_last,.byte_key,.byte_ready,
        .coarse(),.error
    );
endmodule
"""
    p.write_text(s)
    p=rtl/'quad_mux.sv'
    s=p.read_text()
    s=s[:s.index('    // One completed picture')]+"    assign coarse = 4'b0001;\n"+s[s.index('    logic found;'):]
    s=s[:s.index('                        7: byte_data')]+"                        7: byte_data <= {4'd8,24'b0,8'd160,32'h41383030};\n"+s[s.index('                    endcase\n                    byte_last'):]
    p.write_text(s.replace('byte_key <= &keys;', 'byte_key <= keys[0];'))
    p=rtl/'rtl.f'
    p.write_text(''.join(x+'\n' for x in p.read_text().splitlines() if x not in ('pilot_scaler.sv','scale720.sv','quad_store.sv'))+'core.sv\n')
    # Explicitly reject split requests and pilot metadata at the BAR.
    sub('dma_bench_wide', [('!write_large;', '!write_large && !pilot_meta && !split;')])
if __name__=='__main__':
    stage_board()
