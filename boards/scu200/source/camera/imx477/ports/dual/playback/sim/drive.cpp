// Timed AXI4 read model. Count observed transactions and compare every
// returned YUYV word with the original padded I420 before encoding.
#include "Vbench.h"
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

constexpr unsigned W=1920, H=1088, V=1080, Y=W*H, BYTES=Y*3/2, WORDS=W*V/2;
constexpr unsigned PERIOD=6250000, STRIDE=WORDS*4, PRIME=16384;
static void check(bool ok,const char *why){ if(!ok) throw std::runtime_error(why); }
struct Marks {
    int first=-1,last=-1,count=0;
    void mark(int t) { if(first<0) first=t; last=t; ++count; }
};
static uint32_t rand32(uint32_t& x) { x^=x<<13; x^=x>>17; x^=x<<5; return x; }
int run(int argc,char **argv){
    Verilated::commandArgs(argc,argv);
    check(argc==7 && std::string(argv[2])=="0" && std::string(argv[4])=="2" &&
          std::string(argv[6])=="-","sim padded.i420 0 frames 2 service -");
    const unsigned frames=std::stoul(argv[3]), service=std::stoul(argv[5]);
    check(frames && frames<=256 && service && service<=65536,"invalid arguments");
    std::ifstream input(argv[1],std::ios::binary),ram;
    input.exceptions(std::ios::badbit|std::ios::failbit);
    if(const char* path=std::getenv("CAM8_RAM")){
        ram.exceptions(std::ios::badbit|std::ios::failbit);
        ram.open(path,std::ios::binary|std::ios::ate);
        uint64_t length=uint64_t(ram.tellg());
        check(length%STRIDE==0 && length>=uint64_t(frames)*STRIDE &&
              length<=uint64_t(256)*STRIDE,"invalid DDR image size");
        ram.seekg(0);
    }
    std::vector<uint8_t> src(BYTES);
    std::vector<uint32_t> slot(WORDS), out_ts(524288);
    std::vector<uint64_t> result(524288);
    auto yuyv=[&](unsigned pos){
        unsigned uv=(pos/(W/2)/2)*(W/2)+pos%(W/2);
        return uint32_t(src[2*pos]) | uint32_t(src[Y+uv])<<8 |
               uint32_t(src[2*pos+1])<<16 | uint32_t(src[Y+Y/4+uv])<<24;
    };
    Vbench d;
    d.frame_count=frames; d.request_valid=d.calibrated=d.rvalid=d.rlast=d.arready=0;
    d.request_last=1; d.rresp=0; d.byte_ready=1;
    d.skip_idle=!std::getenv("CAM8_FULL_CLOCKS");
    auto tick=[&](){d.clk=1;d.eval();};
    d.reset=1; d.clk=0; d.eval(); tick(); d.reset=0;
    // A malformed command latches the queue fault without launching any read.
    d.request_valid=1; d.request_last=0;
    d.clk=0; d.eval(); check(!d.request_ready && !d.arvalid,"read before calibration");
    d.calibrated=1; d.eval(); check(d.request_ready,"missing request handshake"); tick();
    for(unsigned i=0;i<8;++i){
        d.clk=0; d.eval();
        check(d.fault && !d.request_ready && !d.arvalid && !d.slot,"malformed request issued");
        tick();
    }
    d.reset=1; d.clk=0; d.eval(); tick(); d.reset=0;
    d.request_last=1;
    uint32_t rng=0x447720ab;
    for(unsigned frame=0;frame<frames;++frame){
        input.read(reinterpret_cast<char*>(src.data()),BYTES);
        if(ram.is_open()) ram.read(reinterpret_cast<char*>(slot.data()),STRIDE);
        else for(unsigned i=0;i<WORDS;++i) slot[i]=yuyv(i);
        unsigned peak=0,stall1=0,stall2=0,word=0,n=0,paused=0;
        int first_request=-1,last_read=-1,last_input=-1;
        unsigned ar=0,beats=0,pending=0,release=0;
        uint64_t base=0x80000000ULL+uint64_t(frame)*STRIDE;
        bool complete=false;
        Marks planar, enc[2], records[3];
        for(unsigned t=0;t<PERIOD;++t){
            d.arready=!pending && (rand32(rng)&7)!=0;
            if(!d.rvalid && pending && t>=release && (rand32(rng)&3)!=0){
                d.rvalid=1; d.rlast=pending==1;
                check(beats<WORDS/8,"read beyond slot");
                std::memcpy(&d.rdata[0],slot.data()+beats*8,32);
            }
            d.byte_ready=service==1 || (t%service)==0;
            d.clk=0;d.eval();
            if(d.fault || d.missed_deadline){
                std::cerr<<"fault frame="<<frame<<" t="<<t<<" underflow="<<int(d.underflow)
                         <<" protocol="<<int(d.protocol_fault)<<" peak="<<peak<<" words="<<word<<'\n';
                throw std::runtime_error("pipeline fault");
            }
            check(bool(d.request_ready)==(t==0),"wrong frame cadence");
            if(t==0)check(d.slot==frame,"wrong slot");
            if(d.arvalid && d.arready){
                check(!pending && d.araddr==base+ar*512ULL && d.arlen==15 && d.arsize==5 &&
                       d.arburst==1 && (d.araddr&4095)<=3584,"bad read command");
                if(!ar) first_request=t;
                ++ar; pending=16; release=t+12+(rand32(rng)%25);
            }
            bool accepted=d.rvalid && d.rready;
            if(accepted){check(pending>0,"extra read");--pending;++beats;last_read=t;}
            if(d.word_valid){
                unsigned row=word/960,x=word%960;
                check(word<WORDS && t==PRIME+paused+(37500*row+35*x)/14,"camera cadence");
                check(d.word_data==yuyv(word) && bool(d.word_sof)==(word==0) &&
                      bool(d.word_eol)==(x==959),"wrong playback data or framing");
                if(d.word_ready){++word;last_input=t;} else ++paused;
            }
            peak=std::max(peak,unsigned(d.count));stall1+=d.stall_av1;stall2+=d.stall_av2;
            if(d.accept_raw) planar.mark(t);
            if(d.accept1) enc[0].mark(t);
            if(d.accept2) enc[1].mark(t);
            if(d.byte_valid && d.byte_ready){
                check(d.byte_data[2]==8 && n<result.size(),"invalid cam8 beat");
                result[n]=uint64_t(d.byte_data[0]) | uint64_t(d.byte_data[1])<<32;
                out_ts[n++]=t;
                complete=d.byte_last;
            }
            tick();
            if(accepted) d.rvalid=d.rlast=0;
            if(!complete) continue;
            check(!d.count && !d.fault && !pending && word==WORDS && planar.count==BYTES/4 &&
                  beats==129600 && ar==8100,"bad end of picture");
            check(n>8 && (n-8)%17==0,"bad CPR8 size");
            for(unsigned j=0;j<n-8;j+=17){
                check(result[j]<3,"invalid tag");records[result[j]].mark(j);
            }
            int origin=planar.first;
            std::cout<<frame<<' '<<n*8<<' '<<origin<<' '<<last_input-origin<<' '<<planar.last-origin<<' '<<peak<<' '<<stall1<<' '<<stall2;
            for(auto m:enc) std::cout<<' '<<m.first-origin<<' '<<m.last-origin<<' '<<m.count;
            for(auto r:records){
                check(r.count>0,"missing CPR8 record");
                for(auto i:{r.first,r.first+1,r.first+16,r.last,r.last+16}) std::cout<<' '<<out_ts[i]-origin;
            }
            std::cout<<' '<<out_ts[n-8]-origin<<' '<<t-origin<<' '<<PERIOD<<' '<<beats<<' '<<ar<<' '<<first_request<<' '<<last_read<<'\n';
            std::cout.write(reinterpret_cast<const char*>(result.data()),n*8);
            std::cout.flush();
            check(bool(std::cout),"output closed");
            if(!d.skip_idle) for(++t;t<PERIOD;++t){
                d.clk=0;d.eval();
                check(!d.request_ready && !d.fault && !d.arvalid && !d.byte_valid,"bad blanking");
                tick();
            }
            break;
        }
        check(complete,"missed next frame deadline");
    }
    check(d.slot==0,"slot wrap");
    d.final();
    return 0;
}
int main(int argc,char **argv){
    try{return run(argc,argv);}catch(const std::exception& e){std::cerr<<"REPLAY_FAIL "<<e.what()<<std::endl;return 1;}
}
