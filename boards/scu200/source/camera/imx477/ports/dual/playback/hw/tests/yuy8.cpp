// Exercise a complete fixed-rate key and two successors at the codec CDC,
// including invalid byte masks, early TLAST, and random pauses in both directions.
#include "Vcam8_yuy8.h"
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>
static void check(bool ok,const char *msg){ if(!ok) throw std::runtime_error(msg); }
int main(int argc, char **argv) {
    Verilated::commandArgs(argc,argv);
    check(argc==4, "usage: test-yuy8 input.yuyv result.bin frames");
    std::ifstream input(argv[1],std::ios::binary);
    std::ofstream output(argv[2],std::ios::binary);
    input.exceptions(std::ios::badbit|std::ios::failbit);
    output.exceptions(std::ios::badbit|std::ios::failbit);
    constexpr unsigned beats=129600, period=6250000;
    std::vector<uint8_t> pic(beats*32);
    uint32_t rng=0xb98ee;
    auto random=[&](){ rng^=rng<<13; rng^=rng>>17; rng^=rng<<5; return rng; };
    Vcam8_yuy8 d;
    auto tick=[&](){d.clk=1; d.eval();d.clk=0;d.eval();};
    d.clk=0;
    for(int bad=0;bad<2;++bad){
        d.in_valid=0; d.reset=1; tick();
        d.reset=0; d.in_valid=1; d.in_last=bad; d.in_data[8]=bad?~0u:0u;
        d.eval(); check(d.in_ready,"no ingress"); tick();
        for(int i=0;i<5;++i){
            check(!d.in_ready && d.stream_error && !d.byte_valid,"malformed packet escaped"); tick();
        }
    }
    d.reset=1; d.in_valid=0; tick(); d.reset=0;
    const unsigned frames=std::stoul(argv[3]);
    unsigned tx=0,rx=0,beat=0,start=0,n=0;
    bool held=false;
    uint64_t frozen=0;
    for(uint64_t i=0;i<uint64_t(frames)*period+period && rx<frames;++i) {
        if(tx<frames && !d.in_valid && (random()&3)!=0){
            if(beat==0) input.read(reinterpret_cast<char*>(pic.data()),pic.size());
            std::memcpy(&d.in_data[0],pic.data()+beat*32,32);
            d.in_last=beat==beats-1;
            d.in_data[8]=~0u; d.in_valid=1;
        }
        d.byte_ready=(random()&3)!=0;
        d.eval();
        check(!d.stream_error,"replay fault");
        bool acc=d.in_valid && d.in_ready;
        if(acc){
            if(beat==0){
                check(tx==rx && (!tx || i-start==period),"frame pacing or overlap");
                start=i;
            }
            if(++beat==beats){ ++tx; beat=0; }
        }
        uint64_t word=uint64_t(d.byte_data[0]) | uint64_t(d.byte_data[1])<<32;
        if(held) check(d.byte_valid && word==frozen,"output changed during stall");
        held=d.byte_valid && !d.byte_ready;
        frozen=word;
        if(d.byte_valid && d.byte_ready){
            check(d.byte_data[2]==8,"bad byte count");
            output.write(reinterpret_cast<char*>(&word),8);
            n+=8;
            if(d.byte_last){
                check(tx==rx+1 && i-start<period && n<=4194304,"bad completion");
                std::cout<<rx<<" "<<n<<" "<<start<<" "<<i-start<<std::endl;
                n=0; ++rx;
            }
        }
        tick(); if(acc) d.in_valid=0;
    }
    check(rx==frames,"timeout");
    d.final();
}
