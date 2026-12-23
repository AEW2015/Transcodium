// Synthetic AXI subordinate with independent channel stalls, an address-aware
// RAM and a second, linear codec oracle. No memory controller or board model.
#include "Vlast_axi.h"
#include "port.hpp"
using namespace std;
using namespace dram_sim;
static V update(V prev,const V &x) {
    U carry=(prev[3]>>31)?0x87:0;
    for(int i=0;i<4;++i) { U a=prev[i]; prev[i]=(a<<1)^carry^x[i]; carry=a>>31; }
    return prev;
}
static Picture make_pic(int p,int f,string root) {
    Picture a(sizes[p]*2);
    if(root.size()) {
        auto path=root+"/"+to_string(heights[p])+"p30/"+to_string(f)+".env.last";
        ifstream src(path,ios::binary);
        if(!src || !src.read(reinterpret_cast<char*>(a.data()),a.size()*16) || src.peek()!=EOF)
            throw runtime_error("missing/wrong length "+path);
    } else for(U i=0;i<a.size();++i)
        a[i]={U(0xf7800000|(p<<16)|f),i,~i,U((0x10531a3u+i)*0x28fa39du+f)};
    return a;
}
struct Bench {
    Vlast_axi d;
    Port<Vlast_axi> port{d};
    Picture prev;
    U at=0,ct=0,codec=0,generation=0;
    U bank=0,phase=0;
    bool inreset=false;
    // 83 1/3 MHz and 150 MHz. In each interval, sample simultaneous
    // handshakes just before the common active edge.
    void tick() {
        do {
            bool c=ct<=at, a=at<=ct;
            d.codec_clk=0; d.axi_clk=0;
            if(a && !inreset) port.drive();
            d.eval();
            if(a && !inreset) port.pre();
            if(c){ct+=9; ++codec;}
            if(a) at+=5;
            d.codec_clk=c; d.axi_clk=a; d.eval();
            if(a && !inreset) port.post();
            if(c) break;
        }while(true);
    }
    void reset() {
        d.trained=d.reset_n=d.abort_frame=d.commit_valid=d.frame_valid=d.wr_valid=d.rd_ready=0;
        d.profile=d.key=0;
        prev.clear(); bank=generation=0; port.begin(0,nullptr,true,NORMAL);
        inreset=true;
        for(int i=0;i<5;++i) tick();
        inreset=false; d.reset_n=1;
        for(int i=0;i<13;++i) {tick(); require(!d.frame_ready,"request before training");}
        d.trained=1;
        for(int i=0;i<25 && !d.frame_ready;++i) tick();
        require(d.frame_ready && !d.busy && !d.committed_valid && !d.fault &&
                !d.commit_done && !d.rd_valid && !d.wr_ready && !d.error_code,"bad reset");
    }
    void failure(Inject inject,int code) {
        d.wr_valid=d.rd_ready=d.commit_valid=d.frame_valid=0;
        for(int j=0;j<25;++j) {
            tick();
            require(d.generation==generation && d.committed_bank==bank && !d.commit_done,
                    "partial generation committed");
        }
        if(!d.fault || int(d.error_code)!=code) throw runtime_error("expect "+to_string(code)+", got "+to_string(d.error_code));
        require(!d.frame_ready && !d.wr_ready && !d.rd_valid && !d.commit_ready,"fault not sticky");
        fprintf(stderr,"PASS inject=%u code=%d generation=%u\n",U(inject),code,generation);
    }
    static U p99(vector<U> data) {
        if(data.empty()) return 0;
        sort(data.begin(),data.end()); return data[(99*data.size()+99)/100-1];
    }
    void frame(int p, bool key, int f, string archive="", bool paced=false, Inject inject=NORMAL,int code=0) {
        auto pic=make_pic(p,f,archive);
        U n=pic.size(), wr=0,rd=0,start=codec;
        port.begin(bank,&pic,key,inject);
        require(d.frame_ready,"not ready");
        d.profile=p; d.key=key; d.frame_valid=1; tick(); d.frame_valid=0;
        require(d.busy,"no start");
        V rsum{},wsum{},rd_hold{};
        bool hold=false;
        U countdown=0,drain=0;
        for(;;) {
            require(codec-start<3000000,"frame timeout");
            require(d.generation==generation && d.committed_bank==bank,"early commit");
            if(d.error_code || d.fault) {
                if(inject==NORMAL) throw runtime_error("unexpected fault "+to_string(d.error_code));
                failure(inject,code);
                return;
            }
            if((inject==ABORT || inject==UNTRAINED || inject==MID_RESET) && port.layer>=128 && port.nw>4){
                if(inject==MID_RESET) {
                    reset();
                    fprintf(stderr,"PASS mid-transfer coordinated reset, stale DRAM retained\n");
                    return;
                }
                if(inject==ABORT) d.abort_frame=1;
                else d.trained=0;
            }
            if(d.drained) {
                require(wr==n && rd==(key?0:n) && d.commit_ready && !d.wr_ready && !d.rd_valid,"premature drain");
                if(inject==ABORT_DRAIN){ d.abort_frame=1; failure(inject,code); return; }
                if(++drain==23) break;
            }
            // Saturation random stream or a 17-beat codec cadence with
            // 143 idle codec cycles after each pair of parallel block bursts.
            bool room=!paced || !countdown;
            U limit=paced?min(n,(phase+1)*17):n;
            if(!d.wr_valid && room && wr<limit && (paced || rng()%8>1)) {
                d.wr_valid=1; put(d.wr_data,pic[wr]);
            }
            d.rd_ready=room && !key && rd<limit && (paced || rng()%8>1);
            d.eval();
            if(hold && inject==NORMAL) require(d.rd_valid && get<4>(d.rd_data)==rd_hold,"codec data changed while stalled");
            hold=d.rd_valid && !d.rd_ready;
            if(hold) rd_hold=get<4>(d.rd_data);
            bool take_w=d.wr_valid && d.wr_ready;
            bool take_r=d.rd_valid && d.rd_ready;
            if(take_w) wsum=update(wsum,pic.at(wr++));
            if(take_r) {
                require(!key && rd<prev.size() && get<4>(d.rd_data)==prev.at(rd),"prior reference mismatch");
                rsum=update(rsum,prev[rd++]);
            }
            if(countdown) --countdown;
            if(paced && wr==limit && (key || rd==limit) && limit<n) {++phase; countdown=143;}
            tick();
            if(take_w) d.wr_valid=0;
        }
        phase=0;
        require(inject==NORMAL,"expected failure missing");
        require(d.reads_consumed==rd && d.writes_accepted==wr && get<4>(d.read_check)==rsum &&
                get<4>(d.write_check)==wsum,"codec checks or totals");
        port.finish();
        d.commit_valid=1; tick(); d.commit_valid=0;
        for(int j=0;j<30 && !d.commit_done;++j) tick();
        ++generation; bank^=1;
        require(d.generation==generation && d.committed_bank==bank && d.committed_valid && d.commit_done &&
                d.committed_profile==p && d.frame_ready && !d.busy,"commit failed");
        if(code!=-1) printf("%s,%u,%d,%d,%s,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u\n",
                archive.empty()?"tag":"replay",heights[p],f,int(key),paced?"paced":"saturated",base,
                generation,n*16,codec-start,d.starvation,d.write_stalls,d.drain_wait,d.prior_beats,d.write_beats,
                d.verify_beats,d.prior_bursts,d.write_bursts,d.verify_bursts,d.write_replies,d.read_wait,d.write_wait,
                d.max_prefetch,d.max_gather,d.fifo_hold,d.fifo_empty,p99(port.read_samples),p99(port.first),
                d.max_first_latency,port.refresh,port.early_w);
        prev=move(pic);
    }
    void run(string archive) {
        printf("source,height,index,key,mode,base,generation,bytes,codec_ticks,starvation,write_stalls,drain_wait,prior_beats,write_beats,verify_beats,prior_bursts,write_bursts,verify_bursts,write_replies,read_wait,write_wait,max_prefetch,max_gather,fifo_hold,fifo_empty,p99_prior_axi,p99_all_axi,max_first_axi,blackout_axi,w_before_aw\n");
        reset();
        for(int p=0;p<5;p++) for(int f=0;f<3;++f) frame(p,!f,f);
        for(int p=0;p<2;p++) for(int f=0;f<3;++f) frame(p,!f,f,archive,true);
        struct Case {Inject err; int code;};
        const Case tests[]={{ABORT,1},{UNTRAINED,2},{STALE_B,5},{STALE_R,6},{BID,7},{BERR,7},
            {RID,8},{RERR,8},{EARLY_LAST,9},{NO_LAST,9},{MISMATCH,10},{W_TIMEOUT,11},{B_TIMEOUT,11},
            {R_TIMEOUT,12},{AR_TIMEOUT,12},{ABORT_DRAIN,1},{MID_RESET,0},{RESIZE,4}};
        for(auto t:tests) {
            reset(); frame(0,true,0,"",false,NORMAL,-1);
            frame(t.err==RESIZE?1:0,false,1,"",false,t.err,t.code);
        }
        reset(); frame(0,false,0,"",false,LACK_KEY,4);
        reset(); frame(5,true,0,"",false,UNSUPPORTED,4);
        reset(); d.trained=0; for(int i=0;i<6;++i)tick(); d.trained=1; failure(RETRAIN,2);
        reset(); frame(0,true,5,"",false,NORMAL,-1); frame(0,false,6,"",false,NORMAL,-1);
        fprintf(stderr,"PASS aligned_address=0x%x, all tests, 21 successful logged frames and 21 negative cases\n",base);
    }
};
int main(int argc,char **argv) {
    Bench bench;
    try {bench.run(argc==2?argv[1]:"");} catch(const exception &e) {
        fprintf(stderr,"FAIL codec=%u axi=%u err=%u committed=%u profile=%u rd=%u wr=%u layer=%u check=%u prior=%u %s\n",
            bench.codec,bench.port.clock,bench.d.error_code,bench.d.generation,bench.d.profile,
            bench.d.reads_consumed,bench.d.writes_accepted,bench.port.layer,bench.port.check,bench.port.prior,e.what());
        return 1;
    }
}
