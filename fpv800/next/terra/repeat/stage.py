"""Stage the frozen H mix application without modifying its RTL or AXI model."""
from pathlib import Path
import hashlib, json, shutil,sys
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
RTL=ROOT/'next/cad/H/mix/rtl'
expected=json.loads((RTL.parent/'candidate.json').read_text())['expected']
files=[Path(f).name for f in (ROOT/'B/sources.f').read_text().splitlines()]
files+=['ingress_pair.sv','aligned_sad.sv','motion_cache.sv','motion_axi.sv','stream_cdc.sv','strip_store.sv','fpv_mv_syntax.sv']
out=HERE/'work'
out.mkdir(exist_ok=False)
for f in files:
    assert hashlib.sha256((RTL/f).read_bytes()).hexdigest()==expected['inputs/'+f],f
    shutil.copy(RTL/f,out/f)
(out/'files.f').write_text('\n'.join(files)+'\n')
shutil.copy(ROOT/'E/ddr/matched/build/shared-H/verify/port.hpp',out)
original=(RTL/'ingress_pair.sv').read_text()
ports=original[original.index('    input wire axi_clk,'):].split('\n);',1)[0]
assert ports.count('output logic error')==1
observed={
    1:'committed_valid committed_bank latency_valid latency_verify commit_done wr_valid wr_ready rd_valid rd_ready available',
    4:'selected rate_hint',
    8:'error_code',
    7:'max_prefetch max_gather',
    32:'generation prior_beats verify_beats write_beats prior_bursts verify_bursts write_bursts write_replies read_wait write_wait max_first_latency fifo_hold fifo_empty first_latency starvation write_stalls drain_wait',
    128:'wr_data'
}
wires={name:(width,'dut.'+name)for width,names in observed.items() for name in names.split()}
wires['dispatch']=(1,'dut.start && dut.plane==0')
prefix='dut.lane.encoder.'
for width,names in ((16,'actual'),(28,'target'),(29,'excess'),(4,'pressure'),(1,'anchor_ready queue_ready retire'),(11,'block_x block_y')):
    for k in names.split():wires[k]=(width,prefix+k)
for k,width,expr in [('send',1,'dispatch && '+prefix+'queue_ready'),('request',1,'state==1'),('filled_coeff',1,'coeff_valid && '+prefix+'coeff_ready'),('packed_coeff',80,'queue.packed_input'),('nqueued',2,'queue.queued'),('limit',4,'worker.rate_limit')]:
    wires[k]=(width,prefix+expr)
text='`timescale 1ns/1ps\nmodule fast(\n'
for name,(width,expr) in wires.items():text+=f'    output wire [{width-1}:0] {name},\n'
text+=ports+'\n);\n    ingress_pair dut (.*);\n'
for k,(_,expr) in wires.items():text+=f'    assign {k}={expr};\n'
(out/'fast.sv').write_text(text+'endmodule\n')
def one(text,old,new):
    assert text.count(old)==1
    return text.replace(old,new)
src=(ROOT/'duel/terra/fast/driver.cpp').read_text()
src=one(src,'    bool done=false;',r"""    bool done=false;
    auto option=[](const char *name) -> U {
        return getenv(name)?strtoul(getenv(name),nullptr,0):0;
    };
    // The regular feed offers three words in four codec clocks with
    // catch-up. Skipping a slot only delays an unissued word.
    U single=option("HOST_CYCLE"), interval=option("HOST_PERIOD"), width=option("HOST_GAP");
    U phase=option("HOST_PHASE"), axi=option("AXI_SEED"), blackout=option("AXI_GAP");
    if(!key) {single=interval=width=phase=axi=blackout=0;}
    if(axi) seed=axi;
    ofstream trace(string(output)+".csv");
    trace<<"block,cycle,x,y,sent,actual,target,excess,pressure,queued,retired,source_wait,anchor_wait,queue_wait,write_stalls,hint,y_limit,y_nonzero,uv_nonzero,coeff_hash\n";
    U issued=0,retired=0,source_wait=0,anchor_wait=0,queue_wait=0,stalls=0,closed=0;
    U coeff_rows=0,ynz=0,uvnz=0;
    uint64_t hash=0;
    """)
src=one(src,'        if(!d.frame_valid && sent<WORDS && sent<(cycles*3/4)){',r"""        bool miss=(single && cycles>=single && cycles<single+width) ||
                  (interval && (cycles%interval)<width);
        if(!d.host_valid && !miss && !d.frame_valid && sent<WORDS && sent<((cycles*3+phase)/4)){""")
src=one(src,'        dram.drive();',r"""        dram.drive();
        if(blackout && (cycles%20000)<blackout) d.axi_wready=0;""")
src=one(src,'        if(d.dispatch){++pressure',r"""        if(d.request && !d.available && d.anchor_ready && d.queue_ready) ++source_wait;
        if(d.request && !d.anchor_ready) ++anchor_wait;
        if(d.request && !d.queue_ready) ++queue_wait;
        if(d.wr_valid && !d.wr_ready) ++stalls;
        if(d.send){
            require(issued==closed,"unfinished block");
            int ex=int(d.excess); if(ex&(1<<28)) ex-=1<<29;
            trace<<issued++<<','<<cycles<<','<<d.block_x<<','<<d.block_y<<','<<sent
                 <<','<<d.actual<<','<<d.target<<','<<ex<<','<<U(d.pressure)<<','<<U(d.nqueued)
                 <<','<<retired<<','<<source_wait<<','<<anchor_wait<<','<<queue_wait<<','<<stalls;
            source_wait=anchor_wait=queue_wait=stalls=coeff_rows=ynz=uvnz=0;
            hash=14695981039346656037ull;
        }
        if(d.retire)++retired;
        if(d.filled_coeff){
            if(!coeff_rows)trace<<','<<U(d.rate_hint)<<','<<U(d.limit);
            auto v=get<3>(d.packed_coeff);
            for(int k=0;k<8;++k){
                int bit=k*10;
                U x=((uint64_t(v[bit/32])|(uint64_t(v[bit/32+1])<<32))>>(bit%32))&1023;
                if(x)++(coeff_rows<16?ynz:uvnz);
                hash=(hash^x)*1099511628211ull;
            }
            if(++coeff_rows==18){++closed;trace<<','<<ynz<<','<<uvnz<<','<<hash<<"\n";}
        }
        if(d.dispatch){++pressure""")
src=src.replace('uint64_t(v[bit/32+1])','uint64_t(bit<64?v[bit/32+1]:0)')
src=one(src,'    dram.finish();','    require(closed==active && retired==active && trace.good(),"trace mismatch");\n    dram.finish();')
(out/'driver.cpp').write_text(src)
