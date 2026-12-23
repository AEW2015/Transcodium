#pragma once
// Simulation-only AXI responder. Instantiate Port<MyDut> in the given namespace.
#ifndef STORE_BASE
#define STORE_BASE 0x1000000
#endif
#include <algorithm>
#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>
namespace motion_sim {
using namespace std;
using U=uint32_t;
using V=array<U,4>;
using Beat=array<U,8>;
using Picture=vector<V>;
constexpr U sizes[]={8160,15232,18360,32640,69360,0,0,0};
constexpr U heights[]={360,480,540,720,1080};
constexpr U base=STORE_BASE, stride=4194304;
static U seed=0x5184dd;
static U rng(){ seed^=seed<<13; seed^=seed>>17; seed^=seed<<5; return seed; }
static void require(bool ok,const char *msg){ if(!ok) throw runtime_error(msg); }
template<size_t n,typename T> static array<U,n> get(const T &x) {
    array<U,n> out; for(size_t i=0;i<n;++i) out[i]=x[i]; return out;
}
template<typename T,size_t n> static void put(T &x,const array<U,n> &y) {
    for(size_t i=0;i<n;++i) x[i]=y[i];
}
enum Inject {NORMAL,ABORT,UNTRAINED,STALE_B,STALE_R,BID,BERR,RID,RERR,
             EARLY_LAST,NO_LAST,MISMATCH,B_TIMEOUT,R_TIMEOUT,W_TIMEOUT,AR_TIMEOUT,
             MID_RESET,UNSUPPORTED,LACK_KEY,RESIZE,ABORT_DRAIN,RETRAIN};
template<typename Model> struct Port {
    Model &d;
    vector<Beat> ram[2]; // This persists across resets. Only a commit defines validity.
    const Picture *next=nullptr;
    Inject inject=NORMAL;
    U clock=0, prior=0, layer=0, check=0, aw=0, ar=0, ver=0, b=0, total=0, bank=0;
    U addr=0, wlen=0, nw=0, bdelay=0, araddr=0, rlen=0, nr=0, rdelay=0, rtick=0;
    bool have_aw=false,pending_b=false,reading=false,verify=false,prev_aw=false,prev_ar=false,prev_w=false;
    bool want_prior=false;
    U aw_stalled=0,ar_stalled=0,w_stalled=0,refresh=0,held_aw=0,held_ar=0;
    Beat held_w{},temp[64]{};
    U hold_aw_len=0,hold_ar_len=0,hold_wlast=0,early_w=0,stalled_r=0;
    vector<U> first,read_samples;
    explicit Port(Model &m):d(m) {for(auto &v:ram) v.resize(sizes[4]);}
    U prior_word(U linear) const {
        U pairs=total==8160 ? 20:28;
        U y=(linear/17)/pairs,x=((linear/17)%pairs)*2;
        U block=((y/4)*(pairs/2)+x/4)*16;
        for(U b=0;b<2;++b) {
            block+=((x>>b)&1)<<(b*2);
            block+=((y>>b)&1)<<(b*2+1);
        }
        return (block/2)*17+linear%17;
    }
    U address(bool verifying,U pos) const {return base+((verifying?1-bank:bank)*stride)+32*pos;}
    U span(U pos) const {return min({64u,total-pos,128u-((base/32+pos)%128)});}
    void begin(U old,const Picture *data,bool key,Inject err,U beats=0) {
        bank=old; next=data; total=next?next->size()/2:beats; inject=err; want_prior=!key;
        prior=layer=check=aw=ar=ver=b=wlen=nw=bdelay=rlen=nr=rdelay=0;
        have_aw=pending_b=reading=prev_aw=prev_ar=prev_w=false;
        aw_stalled=ar_stalled=w_stalled=refresh=early_w=stalled_r=0;
        first.clear(); read_samples.clear();
        d.axi_bvalid=d.axi_rvalid=d.axi_rlast=d.axi_bid=d.axi_rid=d.axi_rresp=d.axi_bresp=0;
        d.axi_awready=d.axi_arready=d.axi_wready=0;
    }
    void drive() {
        clock++;
        bool pause=clock%529<13; refresh+=pause;
        // Withhold AW through WLAST on burst zero. Subsequent bursts offer
        // independent W, AW and AR stalls. Gaps include a synthetic blackout.
        d.axi_awready=!pause && (aw>0 || (total && nw==span(0))) && rng()%8>=2;
        d.axi_wready=!pause && inject!=W_TIMEOUT && rng()%8>=2;
        d.axi_arready=!pause && inject!=AR_TIMEOUT && rng()%8>=2;
        if(pending_b && bdelay) --bdelay;
        if(reading && rdelay) --rdelay;
        if(!d.axi_bvalid && pending_b && !bdelay && !pause && inject!=B_TIMEOUT) {
            d.axi_bvalid=1; d.axi_bresp=inject==BERR ? 2:0; d.axi_bid=inject==BID;
        }
        if(!d.axi_rvalid && reading && !rdelay && !pause && inject!=R_TIMEOUT && rng()%8>=2) {
            Beat value=ram[verify?1-bank:bank].at((verify?check:prior_word(prior)));
            if(inject==MISMATCH && verify && nr==13) value[7]^=4;
            put(d.axi_rdata,value);
            d.axi_rvalid=1; d.axi_rresp=inject==RERR?3:0; d.axi_rid=inject==RID;
            d.axi_rlast=(nr+1==rlen && inject!=NO_LAST) || (nr==0 && inject==EARLY_LAST);
        }
        if(inject==STALE_B) d.axi_bvalid=1;
        if(inject==STALE_R) d.axi_rvalid=1;
    }
    bool drop_b=false,drop_r=false,first_sample=false,sample_check=false;
    U sample=0;
    void pre() {
        if(prev_aw) require(d.axi_awvalid && d.axi_awaddr==held_aw && d.axi_awlen==hold_aw_len,"AW changed while stalled");
        if(prev_ar) require(d.axi_arvalid && d.axi_araddr==held_ar && d.axi_arlen==hold_ar_len,"AR changed while stalled");
        if(prev_w) require(d.axi_wvalid && get<8>(d.axi_wdata)==held_w && d.axi_wlast==hold_wlast,"W changed while stalled");
        prev_aw=d.axi_awvalid && !d.axi_awready;
        prev_ar=d.axi_arvalid && !d.axi_arready;
        prev_w=d.axi_wvalid && !d.axi_wready;
        if(prev_aw){held_aw=d.axi_awaddr; hold_aw_len=d.axi_awlen; ++aw_stalled;}
        if(prev_ar){held_ar=d.axi_araddr; hold_ar_len=d.axi_arlen; ++ar_stalled;}
        if(prev_w){held_w=get<8>(d.axi_wdata); hold_wlast=d.axi_wlast; ++w_stalled;}
        bool accept_aw=d.axi_awvalid && d.axi_awready;
        bool accept_ar=d.axi_arvalid && d.axi_arready;
        bool accept_w=d.axi_wvalid && d.axi_wready;
        if(d.axi_awvalid) require(!d.axi_awid && d.axi_awsize==5 && d.axi_awburst==1 &&
                !d.axi_awqos && d.axi_awaddr==address(true,layer) && U(d.axi_awlen+1)==span(layer),"illegal AW");
        if(d.axi_arvalid) require(!d.axi_arid && d.axi_arsize==5 && d.axi_arburst==1 &&
                !d.axi_arqos && (d.axi_araddr&31)==0 && d.axi_arlen<64 &&
                (d.axi_araddr&4095)+(d.axi_arlen+1)*32<=4096,"illegal AR");
        if(d.axi_wvalid) require(d.axi_wstrb==~U(0) && d.axi_wlast==(nw+1==span(layer)),"WSTRB or WLAST");
        if(accept_aw) {
            require(!have_aw && !pending_b && layer<total,"multiple AW");
            addr=d.axi_awaddr; wlen=d.axi_awlen+1; have_aw=true; ++aw;
        }
        if(accept_w) {
            require(!pending_b && nw<span(layer),"excess W");
            if(!have_aw) ++early_w;
            auto beat=get<8>(d.axi_wdata);
            if(next) for(int j=0;j<8;++j)
                require(beat[j]==next->at(2*(layer+nw)+j/4)[j%4],"replacement data/order mismatch");
            temp[nw++]=beat;
        }
        if(have_aw && nw==wlen) {
            U off=(addr-base-(1-bank)*stride)/32;
            for(U j=0;j<nw;++j) ram[1-bank].at(off+j)=temp[j];
            layer+=nw; nw=0; have_aw=false; pending_b=true; bdelay=2+rng()%19;
        }
        drop_b=d.axi_bvalid && d.axi_bready;
        if(drop_b) { require(pending_b,"B without transaction"); pending_b=false; ++b; }
        if(accept_ar) {
            require(!reading,"concurrent AR");
            araddr=d.axi_araddr; rlen=d.axi_arlen+1; rtick=clock;
            verify=(araddr-base)/stride!=bank;
            U off=verify?check:prior_word(prior);
            U legal=verify?span(off):min(17-prior%17,128-((base/32+off)%128));
            require(araddr==address(verify,off) && off<total && rlen==legal,"AR address, size or order");
            if(verify) {require(ver<b && !pending_b && check+rlen==layer,"verification before B"); ++ver;}
            else { require(want_prior,"prediction read on key"); ++ar; }
            reading=true; nr=0; rdelay=5+rng()%26;
        }
        first_sample=false;
        drop_r=d.axi_rvalid && d.axi_rready;
        if(d.axi_rvalid && !d.axi_rready) ++stalled_r;
        if(drop_r) {
            require(reading,"unexpected R");
            if(nr==0) {
                sample=clock-rtick; first.push_back(sample); first_sample=true;
                sample_check=verify; if(!verify) read_samples.push_back(sample);
            }
            if(verify) ++check; else ++prior;
            if(++nr==rlen) reading=false;
        }
    }
    void post() {
        if(drop_r) d.axi_rvalid=0;
        if(drop_b) d.axi_bvalid=0;
        require(d.latency_valid==first_sample && (!first_sample ||
             (d.first_latency==sample && d.latency_verify==sample_check)),"latency sampler mismatch");
    }
    void finish() {
        require(!pending_b && !reading && !have_aw && !nw && !prev_ar && !prev_aw && !prev_w,"undrained transaction");
        U expected_ar=0;
        if(want_prior) for(U i=0;i<total;i+=17)
            expected_ar+=1+(((base/32+i)%128)>111);
        require(prior==(want_prior?total:0) && layer==total && check==total &&
            b==aw && aw==ver && ar==expected_ar,"bad scoreboard totals");
        require(d.prior_beats==prior && d.write_beats==layer && d.verify_beats==check &&
            d.write_bursts==aw && d.write_replies==b && d.verify_bursts==ver &&
            d.prior_bursts==ar && d.max_first_latency==*max_element(first.begin(),first.end()),
            "bad controller counters");
        require(early_w>=span(0) && aw_stalled && ar_stalled && w_stalled && refresh && !stalled_r,
                "did not exercise independent stalls or accepted AR overcommitted");
        require(d.max_prefetch==(want_prior?17:0) && d.max_gather==64,"bad occupancy maxima");
    }
};
}
