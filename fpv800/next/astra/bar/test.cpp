// Compare BAR TLP transactions, including completions under stalls and resets.
#include "Vcompare.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>
static Vcompare d;
static uint64_t ticks, stalls, read_count, writes, resets, probe_pairs;
static uint32_t packet[4], last_write;
static unsigned tx;
static bool stall;
static std::mt19937_64 rng(470013);
static void check(bool ok, const char* msg) {
    if(!ok){
        fprintf(stderr,"FAIL at %llu address=%u %s\n",(unsigned long long)ticks,d.address,msg);
        std::exit(1);
    }
}
static bool tick() {
    check(++ticks < 4000000,"timeout");
    if (d.live || d.probe)
        for(int i=0;i<7;++i) d.status[i]=rng();
    d.clk=0;
    d.eval();
    bool accepted=d.rx_ready && d.rx_valid;
    if (d.bar_write) {++writes;last_write=d.bar_write_data;}
    if (d.tx_valid && !d.tx_ready) ++stalls;
    if (d.tx_valid && d.tx_ready) {
        check(tx<4,"excess response");
        check(bool(d.tx_sop)==(tx==0) && bool(d.tx_eop)==(tx==3),"completion bounds");
        for(unsigned i=0;i<4;++i)
            check(((d.tx_parity>>i)&1U)==unsigned(__builtin_parity((d.tx_data>>(i*8))&255)),"parity");
        packet[tx++]=d.tx_data;
    }
    d.clk=1;
    d.eval();
    if (d.probe) check(d.read0==d.read1,"selected read data");
    return accepted;
}
static void idle(unsigned n) { while (n--) tick(); }
static void reset(unsigned n=3) {
    ++resets;
    d.rst_n=0;d.rx_valid=0;d.cfg_ready=0;d.cfg_done=0;d.tx_ready=0;
    idle(n);
    check(!d.tx_valid && !d.bar_write && !d.cfg_valid && !d.rx_ready, "reset handshake");
    d.rst_n=1;tx=0;
}
static uint32_t encode_addr(unsigned a) {
    return (a&63)<<26 | ((a>>6)&15)<<16;
}
static void beat(uint32_t v,bool first,bool last) {
    if (stall) idle(rng()%3);
    d.rx_data=v;d.rx_sop=first;d.rx_eop=last;d.rx_valid=1;
    while(!tick()){}
    d.rx_valid=0;d.rx_sop=0;d.rx_eop=0;
}
static uint32_t request(unsigned a,bool write=false,uint32_t data=0) {
    d.rx_kind=write?0:1;tx=0;
    beat(write?0x01000040:0x01000000,1,0);
    beat(0x0f234567,0,0);
    beat(encode_addr(a),0,!write);
    if(write){
        auto before=writes;
        beat(data,0,1);
        idle(2);
        check(writes==before+1 && last_write==data && a==d.address && !tx,"posted write");
        return 0;
    }
    while(!d.cfg_valid) tick();
    if (stall) idle(rng()%12);
    d.cfg_ready=1;
    d.cfg_done=!stall;
    tick();
    d.cfg_ready=0;
    if(stall){idle(rng()%14);d.cfg_done=1;tick();}
    d.cfg_done=0;
    while(tx<4){d.tx_ready=!stall || rng()%4==0;tick();}
    d.tx_ready=0;
    check(packet[0]==0x0100004a && packet[1]==0x04004d9c &&
          packet[2]==(((a&31)<<26)|0x00234567),"completion header");
    ++read_count;
    if(a==0)check(packet[3]==0x3743504c,"signature");
    if(a==9)check(packet[3]==16,"tag count");
    if(a>17 || (a>=2 && a<=5) || a==8)check(packet[3]==0,"unmapped");
    return packet[3];
}
// Inject one reset at each successive cycle of the request. Include a
// stalled completion so the reset also terminates an active data transfer.
static void interrupt(bool write,unsigned delay,bool pause) {
    unsigned k=0;
    tx=0;
    uint32_t words[4]={write?0x01000040U:0x01000000U,0x0f234567,encode_addr(12),0x654321ab};
    d.rx_kind=write?0:1;
    d.cfg_ready=1;
    for(unsigned i=0;i<delay;++i){
        d.tx_ready=!pause || i>=15;
        d.cfg_done=d.cfg_valid;
        d.rx_valid=k<(write?4u:3u);
        if(d.rx_valid) { d.rx_data=words[k];d.rx_sop=k==0;d.rx_eop=k==(write?3u:2u); }
        if(tick()) ++k;
    }
    reset(1+delay%4);
    check(request(12)==0,"stale frame id after reset");
    request(12,true,0x1357a000U+delay);
    check(request(12)==0x1357a000U+delay,"first write/read after reset");
}
int main(){
    d.rx_bar0=1;d.cfg_data=0x9c4d;reset();idle(50);
    // Every ordered pair of word addresses, including unchanged selects.
    // Status is a new pseudorandom bit vector on every edge.
    d.probe=1;
    for (unsigned i=0;i<1024;++i)
        for(unsigned j=0;j<1024;++j){
            d.probe_addr=i;tick();d.probe_addr=j;tick();++probe_pairs;
        }
    d.probe=0;
    for(auto dynamic:{false,true}) {
        d.live=dynamic;
        for(auto use_delays:{false,true}) {
            stall=use_delays;
            reset();idle(40);
            // Step coprime with 1024 permutes all BAR0 DWORD addresses.
            for(unsigned a=0;a<1024;++a) request((a*997)&1023);
            for(unsigned a=0;a<1024;++a) {
                uint32_t value=rng();
                request(a,true,value);
                auto returned=request(a);
                if(!dynamic && (a==12 || a==13))check(returned==value,"BAR frame id readback");
            }
        }
    }
    stall=false;d.live=false;
    for(auto write:{true,false})for(auto pause:{true,false})
        for(unsigned delay=0;delay<32;++delay)interrupt(write,delay,pause);
    // Check session reset trigger, release and valid frame generation.
    reset();idle(48);
    request(14,true,1);
    check(request(14)==1,"session reset request");
    idle(40);
    check(request(14)==0,"session reset release");
    request(2,true,1u<<22);request(3,true,2u<<22);request(4,true,3133440);
    request(5,true,16u<<3);request(8,true,1);
    check(request(16)==1,"generation read");
    check((request(1)&1)==1,"busy");
    reset();
    check(request(16)==0,"generation reset");
    printf("ordered_address_pairs,reads,writes,resets,tx_stalls,dma_cycles\n");
    printf("%llu,%llu,%llu,%llu,%llu,%llu\n",(unsigned long long)probe_pairs,
        (unsigned long long)read_count,(unsigned long long)writes,(unsigned long long)resets,
        (unsigned long long)stalls,(unsigned long long)ticks);
    d.final();
}
