#include "Vmotion_axi.h"
#include "motion_port.hpp"
using namespace std;
using namespace motion_sim;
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
    Vmotion_axi d;
    Port<Vmotion_axi> port{d};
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
        d.profile=d.key=d.src_valid=d.motion_enable=d.min_gain_per_sample=0;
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
    struct Goal {
        U wanted,chosen,baseline,best,cost;
        array<V,16> source;
    };
    static U morton(U x,U y,U width) {
        U i=(y/4*((width+63)/64)+x/4)*16;
        for(U j=0;j<2;++j) i|=(((x>>j)&1) | (((y>>j)&1)<<1))<<(2*j);
        return i;
    }
    static uint8_t pixel(const V &word,U pos) {return word[pos/4]>>(8*(pos%4));}
    Goal goal(U x,U y,U width,U height,U threshold,bool noise) {
        U i=morton(x,y,width);
        int dx[]={0,-1,1,0,0,-1,1,-1,1}, dy[]={0,0,0,-1,1,-1,-1,1,1};
        int w=int(width)-int(x)*16,h=int(height)-int(y)*16;
        bool visible=w>0 && h>0;
        w=(w<=0 || w>=16)?16:w; h=(h<=0 || h>=16)?16:h;
        U ref[9];
        for(U k=0;k<9;++k){
            int xx=int(x)+dx[k], yy=int(y)+dy[k];
            bool valid=visible && xx>=0 && yy>=0 && 16*xx+w<=int(width) && 16*yy+h<=int(height);
            ref[k]=valid?morton(xx,yy,width):i;
        }
        Goal g{}; g.best=65536;
        for(int r=0;r<16;++r) for(int c=0;c<16;++c){
            auto v=pixel(prev[17*ref[i%9]+c],r);
            if(noise && i%3==0) v=rng();
            g.source[r][c/4]|=U(v)<<(8*(c%4));
        }
        for(U k=0;k<9;++k){
            U cost=0;
            for(int r=0;r<h;++r) for(int c=0;c<w;++c)
                cost+=abs(int(pixel(g.source[r],c))-int(pixel(prev[17*ref[k]+c],r)));
            if(k==0) g.baseline=cost;
            if(cost<g.best){g.best=cost; g.chosen=k;}
        }
        if(g.baseline-g.best<threshold*w*h) g.chosen=0;
        g.wanted=ref[g.chosen]; g.cost=(g.chosen==0)?g.baseline:g.best;
        return g;
    }
    void frame(int p, int f, string root, Inject inject=NORMAL,int code=0) {
        bool key=f==0, enabled=f>=2;
        U threshold=(f==2?0:8);
        auto pic=make_pic(p,f,root);
        U n=pic.size(), wr=0, rd=0, src=0, start=codec, nblocks=n/17;
        vector<Goal> oracle(nblocks);
        U width=p==0?640:854, height=heights[p];
        if(enabled) for(U y=0;y<((height+63)/64)*4;++y) for(U x=0;x<((width+63)/64)*4;++x)
            oracle.at(morton(x,y,width))=goal(x,y,width,height,threshold,f>=3);
        port.begin(bank,&pic,key,inject);
        require(d.frame_ready,"not ready");
        d.profile=p; d.key=key; d.frame_valid=1; d.motion_enable=enabled; d.min_gain_per_sample=threshold;
        tick(); d.frame_valid=0;
        require(d.busy,"no start");
        V rsum{},psum{},wsum{},rd_hold{};
        if(!key) for(U j=0;j<n;++j) rsum=update(rsum,prev.at(port.prior_word(j/2)*2+j%2));
        bool hold=false; U drain=0; array<U,9> selected{};
        for(;;){
            require(codec-start<1800000,"frame timeout");
            require(d.generation==generation && d.committed_bank==bank,"early commit");
            if(d.error_code || d.fault){
                if(inject==NORMAL) throw runtime_error("unexpected fault "+to_string(d.error_code));
                failure(inject,code); return;
            }
            if(inject==ABORT && rd>=68) d.abort_frame=1;
            if(inject==MID_RESET && rd>=68){ reset(); fprintf(stderr,"PASS partial cache reset\n"); return; }
            if(d.drained) {
                require(wr==n && rd==(key?0:n) && d.commit_ready && !d.wr_ready && !d.rd_valid,"premature drain");
                if(++drain==23) break;
            }
            if(!d.src_valid && enabled && src<nblocks*16 && rng()%8>2) {
                d.src_valid=1; put(d.src_row,oracle.at(src/16).source[src%16]);
            }
            if(!d.wr_valid && wr<n && (key || wr<(rd/17)*17) && rng()%8>1){
                d.wr_valid=1; put(d.wr_data,pic[wr]);
            }
            d.rd_ready=!key && rd<n && rng()%8>=2;
            d.eval();
            if(hold && inject==NORMAL) require(d.rd_valid && get<4>(d.rd_data)==rd_hold,"prediction changed while stalled");
            hold=d.rd_valid && !d.rd_ready;
            if(hold) rd_hold=get<4>(d.rd_data);
            bool take_w=d.wr_valid && d.wr_ready, take_r=d.rd_valid && d.rd_ready, take_src=d.src_valid && d.src_ready;
            if(take_w) wsum=update(wsum,pic.at(wr++));
            if(take_r){
                U i=rd/17;
                const auto &g=oracle.at(i);
                auto expected=prev.at((enabled?g.wanted:i)*17+rd%17);
                require(d.selected==g.chosen,"motion decision");
                require(expected==get<4>(d.rd_data),"motion prediction mismatch");
                if(enabled) require(d.baseline_sad==g.baseline && d.best_sad==g.best && d.selected_sad==g.cost,"SAD");
                if(rd%17==0) selected.at(d.selected)++;
                psum=update(psum,expected); ++rd;
            }
            tick();
            if(take_src){++src; d.src_valid=0;}
            if(take_w) d.wr_valid=0;
        }
        require(inject==NORMAL,"missing fault");
        require(d.reads_consumed==rd && d.writes_accepted==wr && get<4>(d.read_check)==rsum &&
            get<4>(d.prediction_check)==psum && get<4>(d.write_check)==wsum,"codec checks or totals");
        require(d.pair_requests==(key?0:nblocks/2) && src==(enabled?nblocks*16:0),"cache tracking");
        port.finish();
        d.commit_valid=1; tick(); d.commit_valid=0;
        for(int j=0;j<30 && !d.commit_done;++j) tick();
        ++generation; bank^=1;
        require(d.generation==generation && d.committed_bank==bank && d.committed_valid && d.commit_done &&
                d.committed_profile==p && d.frame_ready && !d.busy,"commit failed");
        if(code!=-1){
            printf("%s,%u,%d,%s,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u",
                    root.empty()?"tag":"replay",height,f,key?"key":!enabled?"center":f==2?"translation":"noise",
                    base,generation,n*16,codec-start,d.starvation,d.write_stalls,d.drain_wait,d.prior_beats,
                    d.write_beats,d.verify_beats,d.prior_bursts,d.write_bursts,d.verify_bursts,d.write_replies,
                    p99(port.read_samples),d.max_first_latency,d.pair_requests,d.prediction_stalls);
            for(U x:selected)printf(",%u",x);
            printf("\n");
        }
        prev=move(pic);
    }
    void run(string root){
        puts("source,height,index,mode,base,generation,bytes,codec_ticks,starvation,write_stalls,drain_wait,prior_beats,write_beats,verify_beats,prior_bursts,write_bursts,verify_bursts,write_replies,p99_prior_axi,max_first_axi,pair_requests,prediction_wait,center,left,right,up,down,upleft,upright,downleft,downright");
        reset();
        for(int p=0;p<2;++p) for(int f=0;f<4;++f) frame(p,f,root);
        for(int p=0;p<2;++p) for(int f=0;f<4;++f) frame(p,f,"");
        struct Case {Inject err; int code;};
        const Case tests[]={{ABORT,1},{RID,8},{EARLY_LAST,9},{NO_LAST,9},{MISMATCH,10},
            {BERR,7},{RERR,8},{AR_TIMEOUT,12},{R_TIMEOUT,12},{MID_RESET,0}};
        for(auto t:tests){
            reset(); frame(0,0,"",NORMAL,-1); frame(0,2,"",t.err,t.code);
        }
        reset(); frame(0,0,"",NORMAL,-1); frame(0,2,"",NORMAL,-1);
        fprintf(stderr,"PASS motion address 0x%x, 16 complete tests and 10 injected faults/resets\n",base);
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
