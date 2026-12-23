// Codec-rate test, no physical PCIe model. Feed production ingress directly.
#include "Vfast.h"
#include "verilated.h"
#include "port.hpp"
#include <cstdio>
#include <vector>
using namespace dram_sim;
static Vfast d;
static Port<Vfast> dram{d};
constexpr U WORDS=783360;
static void high(){d.clk=1;d.axi_clk=1;d.eval();}
static void low(){d.clk=0;d.axi_clk=0;d.eval();}
static void init(){
    d.ddr_reset_n=0; d.ddr_trained=0; d.reset=1; d.fault=0; d.frame_valid=0;
    d.host_valid=0; d.host_last=0; d.out_ready=1;
    for(int k=0;k<12;k++){low();high();}
    d.ddr_reset_n=1; d.ddr_trained=1;
    for(int k=0;k<48;k++){low();high();}
    d.reset=0; low();high();
}
static void run(const char *input,const char *output,unsigned long long fid){
    const U total=sizes[(fid>>56)&7],before=d.generation;
    const bool key=(fid>>61)&1;
    vector<U> src(WORDS);
    ifstream f(input,ios::binary);
    f.read(reinterpret_cast<char*>(src.data()),WORDS*4);
    require(f && f.get()==EOF,"wrong input size");
    Picture next;
    vector<uint64_t> response(65536,0);
    d.frame_id=fid; d.frame_valid=1; d.host_valid=0; d.host_last=0;
    dram.begin(d.committed_bank,nullptr,key,NORMAL,total);
    U sent=0, index=0, read=0, ack=0, pressure[16]{}, moved=0, active=0, cycles=0;
    bool done=false;
    while(!done){
        require(++cycles<1750000,"encoder timeout");
        // Model a source FIFO fed on three out of every four codec clocks.
        // After a stall, consume its backlog at full codec speed.
        if(!d.frame_valid && sent<WORDS && sent<(cycles*3/4)){
            d.host_valid=1;
            d.host_data=src[sent];
            d.host_last=(sent+1==WORDS);
        }
        dram.drive();
        low();
        dram.pre();
        bool accepted=d.frame_valid&&d.frame_ready;
        bool sent_now=d.host_valid&&d.host_ready;
        require(!d.error && !d.ddr_fault,"codec or AXI failure");
        if(d.commit_done) ++ack;
        if(d.wr_valid && d.wr_ready) next.push_back(get<4>(d.wr_data));
        if(d.rd_valid && d.rd_ready)++read;
        if(d.dispatch){++pressure[d.rate_hint];moved+=d.selected!=0;active++;}
        if(d.out_valid){
            require(index<65534,"output too large");
            response[index++]=d.out_data;
            done=d.out_last;
        }
        high();
        dram.post();
        if(accepted) d.frame_valid=0;
        if(sent_now){d.host_valid=0;d.host_last=0;++sent;}
    }
    require(ack==1 && d.generation==before+1 && d.committed_valid && sent==WORDS,"bad commit");
    require(next.size()==total*2 && read==(key?0:total*2) && active==total*2/17,"bad block count");
    dram.finish();
    response[65534]=0x37525043ull+((uint64_t(index)*8)<<32);
    ofstream env(output,ios::binary);
    env.write(reinterpret_cast<const char*>(response.data()),response.size()*8);
    ofstream ref(string(output)+".last",ios::binary);
    ref.write(reinterpret_cast<const char*>(next.data()),next.size()*16);
    require(env.good() && ref.good(),"save failed");
    fprintf(stderr,"AXI %llx generation %u bank %u prior %u written %u verified %u replies %u prior_bursts %u write_bursts %u verify_bursts %u max_latency %u read_wait %u write_wait %u starvation %u write_stalls %u drain_wait %u max_prefetch %u max_gather %u refresh_pause %u\n",
            fid,d.generation,d.committed_bank,d.prior_beats,d.write_beats,d.verify_beats,
            d.write_replies,d.prior_bursts,d.write_bursts,d.verify_bursts,d.max_first_latency,
            d.read_wait,d.write_wait,d.starvation,d.write_stalls,d.drain_wait,d.max_prefetch,d.max_gather,dram.refresh);
    fprintf(stderr,"PASS %llx codec_cycles %u cycles %u reads %u writes %u moved %u",fid,cycles,cycles*3,read,U(next.size()),moved);
    for(int k=0;k<16;++k)fprintf(stderr," p%d %u",k,pressure[k]);
    fprintf(stderr,"\n");
}
int main(int argc,char** argv){
    require(argc>1 && argc%4==1,"usage: [tiled envelope fid 0]...");
    Verilated::commandArgs(argc,argv);
    init();
    for(int i=1;i<argc;i+=4)run(argv[i],argv[i+1],strtoull(argv[i+2],nullptr,0));
}
