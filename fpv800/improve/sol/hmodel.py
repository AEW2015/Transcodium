"""Real H ingress and codec, clocked AXI responder with independent stalls."""
from prepare import codec,copy,stage,ROOT,HERE
from stage import sub
import shutil
def prepare(tag='H11'):
    out=HERE/'build'/tag
    p=out/'rtl'
    p.mkdir(parents=True,exist_ok=True)
    files=codec()+['ingress_pair.sv','motion_axi.sv','stream_cdc.sv']
    copy('H',files,p)
    if tag=='H11':print(stage(p))
    elif tag!='H9':raise ValueError(tag)
    (p/'core.f').write_text('\n'.join(files)+'\n')
    shutil.copy(ROOT/'E/ddr/matched/build/shared-H/verify/port.hpp',out)
    raw=(p/'ingress_pair.sv').read_text()
    ports=raw[raw.index('    input wire axi_clk,'):].split('\n);',1)[0]
    observed={
        1:'committed_valid committed_bank latency_valid latency_verify commit_done wr_valid wr_ready rd_valid rd_ready',
        4:'selected rate_hint',
        8:'error_code',
        7:'max_prefetch max_gather',
        32:'generation prior_beats verify_beats write_beats prior_bursts verify_bursts write_bursts write_replies read_wait write_wait max_first_latency fifo_hold fifo_empty first_latency starvation write_stalls drain_wait',
        128:'wr_data rd_data'}
    wires={k:(w,'dut.'+k) for w,names in observed.items() for k in names.split()}
    wires['dispatch']=(1,'dut.start && dut.plane==0')
    wires['search_column']=(1,'dut.memory.cache.sad.ref_valid && dut.memory.cache.sad.ref_ready')
    wires['offset4']=(1,'dut.lane.encoder.syntax.motion.valid && dut.lane.encoder.syntax.motion.ready && dut.lane.encoder.syntax.motion.addr==575')
    text='`timescale 1ns/1ps\nmodule fast(\n'
    for k,(width,expr) in wires.items():text+=f'    output wire [{width-1}:0] {k},\n'
    text+=ports+'\n);\n    ingress_pair dut (.*);\n'
    for k,(_,expr) in wires.items():text+=f'    assign {k}={expr};\n'
    (out/'fast.sv').write_text(text+'endmodule\n')
    src=(ROOT/'duel/terra/fast/driver.cpp').read_text()
    src=sub(src,'constexpr U WORDS=783360;',"""constexpr U WORDS=287744;
    static Picture old;
    static constexpr U nvec="""+tag[1:]+""";
    int dx[]={0,-1,1,0,0,-1,1,-1,1,-2,2}, dy[]={0,0,0,-1,1,-1,-1,1,1,0,0};
    U block(int x,int y) {
        return (y/4*14+x/4)*16+(x&1)+((y&1)<<1)+((x&2)<<1)+((y&2)<<2);
    }
    """)
    src=sub(src,'    bool done=false;',"""    bool done=false;
    dram.next=&next;
    U left=0,right=0,columns=0,cdf=0,ref_block=0;""")
    src=sub(src,'        if(d.rd_valid && d.rd_ready)++read;',"""        columns+=d.search_column;
        cdf+=d.offset4;
        if(d.rd_valid && d.rd_ready){
            if(read%17==0){
                int i=read/17;
                int x=(i/16)%14*4+(i&1)+((i>>1)&2);
                int y=i/(14*16)*4+((i>>1)&1)+((i>>2)&2);
                U v=d.selected;
                require(v<nvec,"bad choice");
                left+=v==9;right+=v==10;
                int rx=x+dx[v],ry=y+dy[v];
                require(!v||(x<54 && y<30 && rx>=0&&ry>=0&&rx*16+min(16,854-x*16)<=854&&ry<30),"visible crop");
                ref_block=block(rx,ry);
            }
            require(old.at(ref_block*17+read%17)==get<4>(d.rd_data),"old neighbour");
            ++read;
        }""")
    src=sub(src,'    dram.finish();',r"""    require(columns==16*nvec*(read/17),"wrong search length");
    dram.finish();
    for(int k=0;k<total*2;k++)for(int j=0;j<4;j++)
      require(next.at(k)[j]==dram.ram[d.committed_bank].at(k/2)[4*(k%2)+j],"committed record");
    old=next;
    fprintf(stderr,"MV %llx left32 %u right32 %u columns %u offset4 %u\n",fid,left,right,columns,cdf);""")
    (out/'driver.cpp').write_text(src)
if __name__=='__main__':
    import sys
    prepare(sys.argv[1])
