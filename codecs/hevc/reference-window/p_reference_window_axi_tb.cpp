#include "Vhevc_p_reference_window_axi.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

constexpr unsigned width=3840,height=2160,luma=width*height;
constexpr uint64_t slot0=0x100000fe0ull,slot1=0x101000000ull;
constexpr unsigned read_id=5;
constexpr std::array<unsigned,3> plane_offset{0,luma,5*luma/4};

static void require(bool condition,const char* message) {
    if(!condition) throw std::runtime_error(message);
}

static uint8_t memory_byte(uint64_t address,unsigned epoch) {
    return uint8_t((address*53)^(address>>5)^(address>>17)^(epoch*41u));
}

struct Window {
    uint64_t base;
    unsigned plane,y,mask;
    std::array<unsigned,9> x;
};

static Window clamped_window(uint64_t base,unsigned plane,unsigned y,int first,unsigned lanes) {
    Window window{base,plane,y,(1u<<lanes)-1,{}};
    const int right=(width>>(plane!=0))-1;
    for(unsigned k=0;k<lanes;++k) window.x[k]=std::clamp(first+int(k),0,right);
    return window;
}

int main() try {
    Vhevc_p_reference_window_axi dut;
    uint64_t cycles=0, address_hash=14695981039346656037ull;
    uint64_t request_hash=14695981039346656037ull;
    auto tick=[&]() {++cycles;dut.clk=1;dut.eval();dut.clk=0;dut.eval();};
    dut.rst=1;
    dut.cancel=0;
    dut.invalidate_surface=0;
    dut.req_valid=0;
    dut.rsp_ready=0;
    dut.arready=0;
    dut.rvalid=0;
    tick();
    dut.rst=0;
    unsigned requests=0,reads=0,two_line=0,clamped=0,epoch=0,errors=0,aborts=0;
    std::mt19937 random(172817);

    auto offer=[&](const Window& window) {
        for (uint64_t field : {window.base, uint64_t(window.plane), uint64_t(window.y), uint64_t(window.mask)})
            request_hash=(request_hash ^ field)*1099511628211ull;
        for (unsigned position : window.x)
            request_hash=(request_hash ^ position)*1099511628211ull;
        dut.req_valid=1;
        dut.surface_base=window.base;
        dut.req_plane=window.plane;
        dut.req_y=window.y;
        dut.req_mask=window.mask;
        for(unsigned j=0;j<5;++j) dut.req_x[j]=0;
        for(unsigned k=0;k<9;++k) dut.req_x[k/2]|=window.x[k]<<(16*(k%2));
        dut.eval();
        require(dut.req_ready,"reference request unexpectedly stalled");
        tick();
        dut.req_valid=0;
        dut.eval();
    };
    auto address=[&](std::array<uint64_t,2> expected,unsigned stalls,bool cancel_before_accept=false) {
        for(unsigned t=0;!dut.arvalid && t<12;++t) tick();
        require(dut.arvalid && !dut.rready && dut.arid==read_id,"missing AXI reference address");
        const uint64_t addr=dut.araddr;
        require((addr==expected[0] || addr==expected[1]) && addr%32==0,"reference read used wrong AXI line");
        for(unsigned t=0;t<stalls;++t) {
            dut.cancel=cancel_before_accept && t==0;
            dut.eval();
            require(dut.arvalid && dut.araddr==addr && dut.arid==read_id && !dut.req_ready && !dut.idle,
                    "AXI address changed under backpressure or cancel");
            tick();
        }
        dut.cancel=0;
        dut.arready=1;
        tick();
        dut.arready=0;
        dut.eval();
        require(dut.rready && !dut.arvalid && !dut.req_ready,"address did not enter response drain");
        address_hash=(address_hash ^ addr)*1099511628211ull;
        ++reads;
        return addr;
    };
    auto beat=[&](uint64_t addr,bool last=true,unsigned response=0,unsigned id=read_id) {
        dut.rvalid=1;
        dut.rlast=last;
        dut.rid=id;
        dut.rresp=response;
        for(unsigned j=0;j<8;++j) dut.rdata[j]=0;
        for(unsigned j=0;j<32;++j) dut.rdata[j/4]|=uint32_t(memory_byte(addr+j,epoch))<<(8*(j%4));
        dut.eval();
        require(dut.rready && !dut.req_ready,"accepted AXI read stopped draining");
        tick();
        dut.rvalid=0;
        dut.eval();
    };
    auto flush=[&]() {
        dut.invalidate_surface=1;
        tick();
        dut.invalidate_surface=0;
        dut.eval();
        require(dut.idle && dut.req_ready && !dut.rsp_valid,"idle invalidation failed");
    };
    auto response=[&](const Window& window,bool error=false,unsigned delay=3) {
        require(dut.rsp_valid && dut.rsp_error==error,"reference response status differs");
        const uint64_t row=window.base+plane_offset[window.plane]+window.y*(width>>(window.plane!=0));
        for(unsigned t=0;t<=delay;++t) {
            require(dut.rsp_valid && dut.rsp_error==error && !dut.req_ready,"reference response changed under stall");
            for(unsigned k=0;k<9;++k) {
                const uint8_t expected=!error && (window.mask&(1u<<k)) ? memory_byte(row+window.x[k],epoch) : 0;
                require(uint8_t(dut.rsp_pixels[k/4]>>(8*(k%4)))==expected,"wrong sampled AXI window byte");
            }
            if(t!=delay) tick();
        }
        dut.rsp_ready=1;
        tick();
        dut.rsp_ready=0;
        dut.eval();
        require(!dut.rsp_valid && dut.req_ready,"reference response did not retire");
        ++requests;
        errors+=error;
    };
    auto verify=[&](const Window& window,int expected_reads=-1) {
#ifdef DECOUPLED_TIMING
        // Cache outcomes cannot change the random draws for later windows.
        std::mt19937 timing(9981 + 19 * requests);
#else
        auto& timing = random;
#endif
        offer(window);
        const uint64_t row=window.base+plane_offset[window.plane]+window.y*(width>>(window.plane!=0));
        const unsigned last=window.mask==15 ? 3 : (window.mask==31 ? 4 : (window.mask==255 ? 7 : 8));
        const std::array<uint64_t,2> expected{(row+window.x[0])&~31ull,(row+window.x[last])&~31ull};
        int count=0;
        for(unsigned t=0;!dut.rsp_valid && t<20;++t) {
            if(dut.arvalid) {
                const uint64_t addr=address(expected,timing()%9);
                for(unsigned delay=timing()%5;delay;--delay) {
                    require(dut.rready && !dut.rsp_valid,"reference read lost during data bubbles");
                    tick();
                }
                beat(addr);
                require(++count<=(expected[0]==expected[1] ? 1 : 2),"redundant read inside one window");
            } else tick();
        }
        response(window,false,timing()%7);
        require(expected_reads<0 || count==expected_reads,"coalesced reads or cache hits differ");
        two_line+=expected[0]!=expected[1];
        clamped+=std::adjacent_find(window.x.begin(),window.x.begin()+last+1)!=window.x.begin()+last+1;
    };

    const Window straddle=clamped_window(slot0,0,0,27,9);
    verify(straddle,2);
    verify(straddle,0);
    verify(clamped_window(slot0,0,0,-3,9),0);
    verify(clamped_window(slot1,1,35,width/2-3,5),1);
    verify(clamped_window(slot1,2,0,30,5),2);
    verify(clamped_window(slot1,0,height-1,width-2,4),1);
    ++epoch;
    flush();
    verify(straddle,2);

    for(unsigned plane=0;plane<3;++plane) {
        const bool expanded_cache = CACHE_LINES > 2;
        flush();
        for(unsigned y=0;y<4;++y) verify(clamped_window(slot0,plane,y,4,4),1);
        for(unsigned y=0;y<4;++y) verify(clamped_window(slot0,plane,y,4,4),expanded_cache ? 0 : 1);
    }

    for(unsigned i=0;i<2400;++i) {
        const unsigned plane=random()%3, phases=plane==0 ? 9 : 5;
        const unsigned width_plane=width>>(plane!=0), height_plane=height>>(plane!=0);
        const int start=int(random()%(width_plane+14))-7;
        verify(clamped_window(random()%2==0 ? slot0 : slot1,plane,random()%height_plane,start,
                              random()%3==0 ? 4 : phases));
    }

    flush();
    Window bad=straddle;
    bad.x[3]+=2;
    offer(bad);
    require(!dut.arvalid,"malformed coordinates escaped to AXI");
    response(bad,true);
    bad=straddle;
    bad.base+=1;
    offer(bad);
    response(bad,true);
    bad=straddle;
    bad.y=height;
    offer(bad);
    response(bad,true);
    bad=straddle;
    bad.mask=0x57;
    offer(bad);
    response(bad,true);

    for(unsigned plane=0;plane<3;++plane) {
        flush();
        const unsigned plane_width=width>>(plane!=0);
        verify(clamped_window(slot0,plane,0,27,8),2);
        verify(clamped_window(slot0,plane,0,27,8),0);
        verify(clamped_window(slot0,plane,0,-5,8),0);
        verify(clamped_window(slot0,plane,0,plane_width-3,8),1);
    }

    bad=clamped_window(slot0,0,0,27,8);
    bad.x[7]+=2;
    offer(bad);
    require(!dut.arvalid,"invalid eighth lane escaped to AXI");
    response(bad,true);

    auto fault=[&](unsigned response_code,unsigned id,bool early) {
        flush();
        offer(straddle);
        const auto addr=address({slot0,slot0},4);
        if(early) {
            beat(addr,false,response_code,id);
            require(!dut.rsp_valid && dut.rready && !dut.idle,"missing RLAST was not drained");
        }
        beat(addr,true,response_code,id);
        response(straddle,true);
    };
    fault(2,read_id,false);
    fault(0,read_id+1,false);
    fault(0,read_id,true);

    auto abort=[&](bool before_address, bool invalidate=false) {
        flush();
        offer(straddle);
        const uint64_t addr=address({slot0,slot0},9,before_address);
        if(!before_address) {
            dut.cancel=!invalidate;
            dut.invalidate_surface=invalidate;
            tick();
            dut.cancel=0;
            dut.invalidate_surface=0;
            dut.eval();
        }
        require(dut.rready && !dut.rsp_valid && !dut.req_ready,"abort released an accepted read");
        beat(addr,false);
        require(dut.rready && !dut.rsp_valid && !dut.idle,"aborted AXI stream did not wait for RLAST");
        beat(addr);
        require(dut.idle && !dut.rsp_valid && dut.req_ready && !dut.arvalid,"aborted read escaped or left stale debt");
        verify(straddle,2);
        ++aborts;
    };
    abort(true);
    abort(false);
    abort(false,true);

    // Cancel with the second address already asserted, then change the memory
    // epoch to expose either cached beat or a stale response in the retry.
    flush();
    offer(straddle);
    beat(address({slot0,slot0},0));
    beat(address({slot0+32,slot0+32},4,true));
    require(dut.idle && !dut.rsp_valid && !dut.arvalid,"canceled successor did not drain");
    ++epoch;
    verify(straddle,2);
    ++aborts;

    // Invalidation during the first retiring R must suppress the second AR.
    flush();
    offer(straddle);
    const uint64_t first = address({slot0,slot0},0);
    dut.invalidate_surface=1;
    beat(first);
    dut.invalidate_surface=0;
    dut.eval();
    require(dut.idle && !dut.rsp_valid && !dut.arvalid,"invalidated refill issued a successor");
    ++epoch;
    verify(straddle,2);
    ++aborts;
    require(two_line && clamped && errors==8 && aborts==5,"reference adapter coverage incomplete");
    std::cout<<"requests="<<requests<<" axi_words="<<reads<<" straddles="<<two_line<<" duplicate_clamps="<<clamped
             <<" errors="<<errors<<" drained_aborts="<<aborts
             <<" cycles="<<cycles<<" address_hash="<<address_hash<<" request_hash="<<request_hash<<"\n";
    return 0;
} catch(const std::exception& failure) {
    std::cerr<<failure.what()<<'\n';
    return 1;
}
