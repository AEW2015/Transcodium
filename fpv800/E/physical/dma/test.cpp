#include "Vcompare.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>
static Vcompare d;
static unsigned steps=0,ratio=3,gen=0,observed=0,rx=0,tx=0,stalls=0,writes=0,last_write=0;
static unsigned snapshots=0,probes=0,blocked=0,observed0=0,early=0;
static bool artificial_pause=false;
static bool dynamic_data=false,source=false;
static uint32_t packet[4];
static std::mt19937_64 rng(8080);
static void check(bool ok,const char* reason) {
    if(!ok) {
        fprintf(stderr,"FAIL %s step=%u gen=%u old=%u new=%u addr=%u\n",
                reason,steps,gen,d.image0[0],d.image1[0],d.address);
        std::exit(1);
    }
}
static uint32_t field(unsigned g,unsigned i) {return i?g*0x913aeb7u+0xa123bc8fu*i:g;}
static void emit() {
    ++gen;for(int i=0;i<8;i++)d.snapshot[i]=field(gen,i);
}
static void check_image() {
    if(!d.rst_n || !d.ddr_reset_n){observed=0;observed0=0;gen=0;for(int i=0;i<8;i++)d.snapshot[i]=0;}
    if(d.image1[0]!=observed) {
        check(d.image1[0]==observed+1,"snapshot skipped or replayed");
        ++observed;++snapshots;
    }
    if(d.image0[0]!=observed0) {
        check(d.image0[0]==observed0+1,"baseline snapshot order");
        ++observed0;
    }
    if(observed0!=observed){
        // result_cdc can reclaim space one source clock earlier than
        // stream_cdc once a completely full FIFO has started draining.
        check(artificial_pause && observed==6 && observed0==5,"unexpected timing difference");
        ++early;
    }
    for(int i=0;i<8;++i){
        check(d.image1[i]==(observed?field(observed,i):0),"torn snapshot");
        check(d.image0[i]==(observed0?field(observed0,i):0),"baseline torn snapshot");
    }
}
static bool tick() {
    check(steps<1000000,"timeout");
    if(dynamic_data)d.stamp=rng();
    bool axi=steps%ratio==0;
    if(axi && source && (steps/ratio)%5==0) emit();
    d.clk=0;d.axi_clk=0;d.eval();
    const bool take=d.rx_ready && d.rx_valid;
    if(take)++rx;
    if(d.bar_write){++writes;last_write=d.bar_write_data;}
    if(d.tx_valid && !d.tx_ready)++stalls;
    if(d.tx_ready && d.tx_valid) {
        check(tx<4,"excess data");
        check(bool(d.tx_sop)==(tx==0) && bool(d.tx_eop)==(tx==3),"packet bounds");
        for(unsigned i=0;i<4;i++)check(((d.tx_parity>>i)&1U)==unsigned(__builtin_parity((d.tx_data>>(8*i))&255)),"parity");
        packet[tx++]=d.tx_data;
    }
    d.clk=1;d.axi_clk=axi;d.eval();++steps;check_image();
    if(d.probe){check(d.read0==d.read1,"direct BAR probe");++probes;}
    return take;
}
static void idle(unsigned n){while(n--)tick();}
static void beat(uint32_t v,bool first,bool last) {
    d.rx_data=v;d.rx_sop=first;d.rx_eop=last;d.rx_valid=1;
    while(!tick()){}
    d.rx_valid=0;d.rx_sop=0;d.rx_eop=0;
}
static void request(unsigned a,bool write=false) {
    d.rx_kind=write?0:1;
    tx=0;
    beat(write?0x01000040:0x01000000,1,0);
    beat(0x0f234567,0,0);
    beat((a&63)<<26 | ((a>>6)&15)<<16,0,!write);
    if(write){
        uint32_t x=rng();auto count=writes;
        beat(x,0,1);idle(4);
        check(writes==count+1 && last_write==x && a==d.address && !tx,"posted write");
        return;
    }
    while(!d.cfg_valid)tick();
    idle(rng()%3);d.cfg_ready=1;tick();d.cfg_ready=0;
    idle(rng()%4);
    d.cfg_done=1;tick();d.cfg_done=0;
    while(tx<4){d.tx_ready=(rng()%3)>0;tick();}
    d.tx_ready=0;
    check(packet[0]==0x0100004a && packet[1]==0x04004d9c && packet[2]==(((a&31)<<26)|0x00234567),"completion header");
    idle(2);
    if(!dynamic_data)check(packet[3]==d.read0 && packet[3]==d.read1,"steady register value");
}
int main(){
    d.rst_n=0;d.ddr_reset_n=0;d.rx_bar0=1;d.cfg_data=0x9c4d;d.stamp=0;
    idle(20);d.rst_n=1;idle(9);d.ddr_reset_n=1;idle(45);
    d.probe=1;dynamic_data=true;source=true;
    for(auto r:{3u,2u,1u,4u}) {
        ratio=r;
        for(int i=0;i<2048;++i){d.probe_addr=i%1024;tick();}
        source=false;idle(45);check(gen==observed,"not drained");
        d.ddr_reset_n=0;idle(5);d.ddr_reset_n=1;idle(60);source=true;
    }
    ratio=3;d.probe=0;
    for(unsigned a=0;a<1024;a++)request(a);
    for(unsigned a=0;a<1024;a++)request(a,true);
    source=false;dynamic_data=false;idle(50);
    check(gen==observed,"not drained before idle read");
    for(unsigned a=0;a<1024;a++)request(a);
    d.rst_n=0;idle(4);d.rst_n=1;idle(60);
    check(!observed,"stale DMA data");
    emit();idle(50);check(observed==1,"first generation after reset");
    for(int i=1;i<8;++i) d.snapshot[i]=rng();
    idle(41);check(observed==1,"updated payload without generation");
    artificial_pause=true;
    // Fill the FIFO while the DMA clock is stopped. Keep the next observation
    // stable under source backpressure until both domains drain.
    for(unsigned i=0;i<50;i++) {
        d.clk=0;d.axi_clk=0;d.eval();
        if(!d.pending && gen<=5)emit();
        d.eval();blocked+=d.pending&&!d.ready;
        d.axi_clk=1;d.eval();
    }
    idle(120);check(blocked && gen==observed && gen==observed0 && early<=ratio,"backpressure recovery");
    artificial_pause=false;
    for(unsigned a=32;a<40;a++)request(a);
    printf("probes,reads,writes,rx_beats,dma_ticks,tx_stalls,verified_snapshots,source_blocked,stopped_clock_skew_dma_ticks\n");
    printf("%u,%u,%u,%u,%u,%u,%u,%u,%u\n",probes,2056u,writes,rx,steps,stalls,snapshots,blocked,early);
    d.final();
}
