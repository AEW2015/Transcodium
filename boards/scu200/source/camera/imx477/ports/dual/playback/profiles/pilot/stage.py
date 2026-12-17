"""Create a simulation-only AV2 Pilot test from profiles/final's AXI stage."""
from pathlib import Path
import shutil,sys,hashlib

def edit(path, before, after):
    data=path.read_text()
    if data.count(before)!=1:
        raise ValueError(f'Unexpected integration point in {path}')
    path.write_text(data.replace(before,after))

def stage(src, dest):
    dest.mkdir(parents=True,exist_ok=False)
    for name in ['probe','bench','rtl']:
        shutil.copytree(src/name,dest/name)
    for name in ['compile.sh','drone.json']:
        shutil.copyfile(src/name,dest/name)
    path=dest/'probe/platform/stream_pair.sv'
    rtl=path.read_text()
    block=rtl[rtl.index('    su65_av1_stream encoder_av1 ('):rtl.index('    av2_stream #(')]
    # CPR8 still requires a nonempty first channel. Deliver one marker at EOF.
    edit(path,block,"""    // Simulation only. There is no AV1 stream.
    assign ready1 = 1'b1;
    assign valid1 = source_valid && !done1;
    assign src1 = valid1 && room1;
    assign last1 = 1'b1;
    assign data1 = 8'h80;
    assign key1 = 1'b1;
    assign abort1 = 1'b0;
""")
    edit(dest/'bench/bench.sv','dut.pair.encoder_av1.worker.active_event','dut.pair.active_event[0]')
    edit(dest/'bench/drive.cpp','Verilated::commandArgs(argc,argv);','''check(argc==8,"need +uv=N");
    Verilated::commandArgs(argc,argv);
    --argc;''')
    path=dest/'probe/rtl/av2_ac_predict.sv'
    edit(path,'    wire [7:0] magnitude = ',"""    // Each mode uses a fixed configuration for the whole simulation.
    integer uv_mode;
    initial if (!$value$plusargs("uv=%d", uv_mode) || uv_mode<0 || uv_mode>7)
        $fatal(1, "Expected +uv=0..7");
    wire [7:0] magnitude = """)
    edit(path,'(!active_event && pos > 10)',"(!active_event && pos > (uv_mode==6 ? 6 : uv_mode==7 ? 12 : 10))")
    # Inter position trails FETCH by one. In FINAL_AC the last sample is at index 35.
    edit(path,"!active_event ? 9'd3 :", """!active_event ?
        ((uv_mode==6 && pos>7) ? 9'd4 : (uv_mode==7 && pos<=6) ? 9'd2 : 9'd3) :""")
    edit(path,'    wire [15:0] reconstructed_uv;',"""    // Each pair of source chroma values represents one 16x16 luma region.
    wire muted = source[15:8] >= 104 && source[15:8] <= 152 &&
                 source[23:16] >= 104 && source[23:16] <= 152;
    wire signed [18:0] uv_step = uv_mode==4 ? 19'sd248 :
                                  uv_mode==5 ? 19'sd392 : 19'sd196;
    wire [15:0] reconstructed_uv;""")
    edit(path,"* 19'sd196;", "* uv_step;")
    edit(path,"        wire [10:0] quantized = {1'b0,product[32:23]};","""        // Input magnitude = 128 * abs(mean - pred). UV DC divides it by 2*step.
        // Reuse the same dead zone. Constant division here is for simulation.
        wire [10:0] quantized = (c==0 || uv_mode<4 || uv_mode>5) ? {1'b0,product[32:23]} :
            (!key && absolute <= limit) ? 11'd0 :
            uv_mode==4 ? 11'((int'(absolute)+248)/496) : 11'((int'(absolute)+392)/784);""")
    edit(path,"        wire [7:0] mean = source[8*c+:8];","""        wire [7:0] unchanged = source[8*c+:8];
        wire [7:0] mean = (c==0) ? unchanged :
                          (uv_mode==3) ? 8'd128 :
                          (uv_mode==2) ? (8'd64 + (unchanged >> 1)) : unchanged;
        wire mute_small = (c!=0) && uv_mode==1 && muted;""")
    edit(path,'rounded <= !key && absolute <= limit ? 0 : scaled+16\'d49;',"""rounded <= ((!key && absolute <= limit) ||
                    (mute_small && absolute <= (key ? 16'd384 : 16'd896))) ?
                    0 : scaled+16'd49;""")
    edit(dest/"compile.sh", "-O3 -j 3 ", "-O3 -j 1 ")
    for file in sorted(p for p in dest.rglob('*') if p.is_file()):
        print(hashlib.sha256(file.read_bytes()).hexdigest(),file.relative_to(dest),sep='  ')

if __name__=='__main__':
    stage(*map(Path,sys.argv[1:]))
