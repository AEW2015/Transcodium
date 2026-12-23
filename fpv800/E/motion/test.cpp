// Drive the real 16-block pixel ring and in-place backing banks. Expected
// candidate coordinates use an independent pixel-space Morton conversion.
#include "Vtest_top.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <random>
#include <vector>
using Word = std::array<uint8_t,16>;
using Record = std::array<Word,17>;
using Input = std::array<Word,24>;
using Image = std::vector<Record>;
static std::mt19937 rng(20261221);
static Vtest_top d;
static int cycles, h, current, tick_count;
static int dx[9]={0,-1,1,0,0,-1,1,-1,1};
static int dy[9]={0,0,0,-1,1,-1,-1,1,1};
static void check(bool ok,const char *why) {
    if(!ok) {
        fprintf(stderr,"FAIL h=%d frame=%d cycle=%d block=%d %s\n",h,tick_count,cycles,current,why);
        std::exit(1);
    }
}
static void tick() { d.clk=1; d.eval(); d.clk=0; d.eval(); }
template<class T> bool same(const T& signal,const Word& expected){
    return !memcmp(&signal[0],expected.data(),16);
}
static int index_of(int x,int y,int width) {
    int offset=0;
    for(int bit=0;bit<2;bit++) {
        offset += ((x>>bit)&1) << (bit*2);
        offset += ((y>>bit)&1) << (bit*2+1);
    }
    return ((y/4)*((width+63)/64)+x/4)*16+offset;
}
static std::vector<Input> real_input;
static std::vector<bool> visible;
static int fixture_frame, fixture_scene;
static Image observed;
struct Truth {
    int ref[9], base, best, choice;
    Input input;
    uint8_t mean[2];
};
static Truth oracle(int x,int y,int width,const Image& last,int threshold,int pattern) {
    int b=index_of(x,y,width);
    Truth t{};
    int cols=std::min(16,width-x*16),rows=std::min(16,h-y*16);
    const bool visible=cols>0 && rows>0;
    if(cols<=0) cols=16;
    if(rows<=0) rows=16;
    for(int k=0;k<9;++k) {
        int xx=x+dx[k], yy=y+dy[k];
        bool legal=visible && xx>=0 && yy>=0 && xx*16+cols<=width && yy*16+rows<=h;
        t.ref[k]=(k==0 || legal) ? index_of(xx,yy,width) : b;
    }
    for(auto& w:t.input) for(auto& byte:w) byte=rng();
    // Directed translations plus noise, equal-cost, and threshold cases.
    if(pattern!=1 || b%4) {
        int wanted=t.ref[b%9];
        for(int i=0;i<rows;i++) for(int j=0;j<cols;j++)
            t.input[i][j]=last[wanted][j][i];
    }
    if(fixture_scene) t.input=real_input.at(b);
    for(int p=0;p<2;p++) {
        int sum=32;
        for(int i=0;i<4;i++) for(auto a:t.input[16+4*p+i]) sum+=a;
        t.mean[p]=sum/64;
    }
    t.best=65536;
    for(int k=0;k<9;k++) {
        int v=0;
        for(int i=0;i<rows;i++) for(int j=0;j<cols;j++)
            v+=std::abs(int(t.input[i][j])-int(last[t.ref[k]][j][i]));
        if(k==0) t.base=v;
        if(v<t.best) {t.best=v; t.choice=k;}
    }
    if(t.base-t.best<threshold*cols*rows) t.choice=0;
    return t;
}
enum Mode {KEY,CENTER,SEARCH,STALL,ABORT,TIE};
static void run(int height,Mode mode, Image& last) {
    ++tick_count;
    h=height;
    int width=h==360?640:854;
    int nx=((width+63)/64)*4,ny=((h+63)/64)*4,n=nx*ny;
    bool key=mode==KEY, enabled=mode!=CENTER && !key, random=mode==STALL || mode==ABORT;
    int gain=mode==TIE?0:random?8:2;
    std::vector<Truth> expected(n);
    if(!key) {
        check(int(last.size())==n,"missing key");
        for(int y=0;y<ny;y++) for(int x=0;x<nx;x++)
            expected[index_of(x,y,width)]=oracle(x,y,width,last,gain,random?1:0);
    }
    Image next(n);
    for(auto &r:next) for(auto &w:r) for(auto &byte:w)
        byte=(mode==CENTER)?uint8_t(74):uint8_t(rng());
    if(fixture_scene) next=observed;
    d.frame_reset=1; d.key=key; d.small_frame=h==360; d.motion_enable=enabled;
    d.min_gain_per_sample=gain; d.wr_valid=0; d.rd_ready=0; d.pixel_valid=0; d.start=0;
    tick();
    check(!d.rd_valid && !d.src_valid && !d.drained && !d.pair_fire,"residual handshake at reset");
    d.frame_reset=0;
    int r=0,w=0,load=0,src=0,scan=0,reads=0,consumer=0,plane=0,row=0;
    int pairs=0,pair=-1,within=0,holds=0,overlap=0,conflicts=0,preempt=0;
    int visible_best=0,visible_base=0,visible_gated=0;
    int seen_vectors=0,chosen_nonzero=0,first_result=0,delay=0;
    std::vector<bool> visited(n/2);
    bool active=false, hold=false, write_pending=false, input_pending=false;
    bool abort=false;
    for(cycles=0;;++cycles) {
        current=r/17;
        check(cycles<1000*n,"timeout waiting for completion");
        d.clk=0;
        // Present replacements eagerly so wr_ready must protect old records.
        // Under stress allow parity conflicts by stalling completion of writes.
        d.wr_valid=w<n*17 && (write_pending || !random || rng()%5!=0);
        if(d.wr_valid) memcpy(&d.wr_data[0],next[w/17][w%17].data(),16);
        d.pixel_valid=!key && load<n*96 && (input_pending || !random || rng()%3);
        d.pixel_x=load%96; d.pixel_y=load/96;
        if(d.pixel_valid) {
            const auto& line=expected[load/96].input[(load%96)/4];
            memcpy(&d.pixel_data,line.data()+4*(load%4),4);
        }
        d.rd_ready=!key && current<=consumer && (!random || rng()%3!=0);
        d.start=0; d.plane=plane;
        d.eval();
        check(!d.invalid,"strip_store rejected valid source");
        if(!key && !active && consumer<current && d.block_available && delay==0) {
            active=true; d.start=1; d.eval();
        }
        if(delay>0) --delay;
        if(d.drained && (key || consumer==n)) break;
        check(!d.drained || w==n*17,"early write drain");
        if(d.row_valid) {
            check(active && consumer<n,"unexpected worker output");
            if(plane==0) check(same(d.pixels,expected[consumer].input[row]),"worker Y corruption");
            else check(d.pixels[0]==expected[consumer].mean[plane-1],"worker UV corruption");
            if(++row==(plane?1:16)) {
                row=0; active=false;
                if(++plane==3) {plane=0; ++consumer;}
                if(random) delay=rng()%90;
            }
        }
        if(d.pair_fire) {
            check(!key && !within && d.pair_id<n/2 && !visited[d.pair_id],"duplicate pair");
            pair=d.pair_id; visited[pair]=true; ++pairs;
            check(pair*34>=w,"addressed fetch after overwritten reference");
        }
        if(d.ref_fire) {
            check(pair>=0,"response outside pair");
            check(same(d.ref_data,last[2*pair+within/17][within%17]),"backing read mismatch");
            ++reads;
            if(++within==34) {within=0;pair=-1;}
        }
        if(d.src_valid) {
            check(enabled && src<n*16,"unexpected source row");
            check(same(d.src_row,expected[src/16].input[src%16]),"selector input mismatch");
            if(d.src_ready) ++src;
        }
        if(d.candidate_fire) {
            int b=scan/144, k=(scan/16)%9, col=scan%16;
            check(enabled && b<n && d.candidate==k && d.column==col,"candidate order");
            check(same(d.candidate_data,last[expected[b].ref[k]][col]),"cached old neighbor changed");
            ++scan;
        }
        if(hold) check(d.rd_valid,"dropped stalled prediction");
        hold=d.rd_valid && !d.rd_ready;
        if(hold) ++holds;
        if(d.rd_valid) {
            check(!key && current<n,"unexpected predictor");
            const auto& t=expected[current];
            int chosen=enabled?t.choice:0;
            check(d.selected==chosen,"wrong vector");
            if(enabled) {
                check(d.baseline_sad==t.base && d.best_sad==t.best,"wrong SAD");
                check(d.selected_sad==(chosen?t.best:t.base),"wrong gated SAD");
            }
            check(same(d.rd_data,last[t.ref[chosen]][r%17]),"chosen record mismatch");
            if(d.rd_ready) {
                if(!r) first_result=cycles;
                if(r%17==0) {
                    seen_vectors|=1<<chosen; chosen_nonzero+=chosen!=0;
                    if(fixture_scene && visible.at(current)) {
                        visible_base+=d.baseline_sad;
                        visible_best+=d.best_sad;
                        visible_gated+=d.selected_sad;
                    }
                }
                ++r;
            }
        }
        write_pending=d.wr_valid && !d.wr_ready;
        input_pending=d.pixel_valid && !d.pixel_ready;
        if(d.wr_ready && d.wr_valid) {check(key || w/17<r/17,"unreleased overwrite"); ++w;}
        if(d.pixel_valid && d.pixel_ready) ++load;
        overlap+=d.overlap; conflicts+=d.conflict; preempt+=d.preempted;
        tick();
        if(mode==ABORT && w>=n*8+51 && hold) {abort=true;break;}
    }
    if(abort) {
        last.clear();
    } else {
        check(w==n*17 && r==(key?0:n*17) && reads==r && !d.rd_valid,"wrong frame counts");
        check(pairs==(key?0:n/2) && pair<0,"incomplete pair scan");
        check(src==(enabled?n*16:0) && scan==(enabled?n*144:0),"selector handshake count");
        check(key || (d.complete && load==n*96 && consumer==n),"incomplete pixel stream");
        if(mode==SEARCH && !fixture_scene) check(seen_vectors==511,"did not exercise every motion vector");
        if(mode==TIE) check(chosen_nonzero==0,"equal-cost center did not win");
        if(random) check(holds && conflicts && overlap,"stress coverage incomplete");
        last.swap(next);
    }
    if(fixture_scene) {
        if(!key) printf("%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d\n",
            h,fixture_scene,fixture_frame,gain,n,pairs,reads,w,r,scan,chosen_nonzero,
            visible_base,visible_best,visible_gated,first_result,cycles);
        fflush(stdout);
        return;
    }
    const char *labels[]={"key","center","search","stalls","interrupted","ties"};
    printf("%d,%s,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%.6f\n",
        h,labels[mode],gain,n,pairs,reads,w,r,src,scan,chosen_nonzero,holds,overlap,conflicts,preempt,
        first_result,cycles,abort,cycles*12e-6);
    fflush(stdout);
}
// Input fixtures contain prior C decoder records. These enter the memory only
// through its regular write port, substituting for the absent inverse transform.
static void read_fixtures() {
    printf("height,scene,frame,threshold,blocks,pairs,backing_reads,writes,replayed,candidate_columns,nonzero_vectors,visible_base_sad,visible_best_sad,visible_chosen_sad,first_result,cycles\n");
    for(int height:{360,480}) {
        int width=height==360?640:854;
        int nx=((width+63)/64)*4,ny=((height+63)/64)*4,n=nx*ny;
        real_input.resize(n); observed.resize(n); visible.resize(n);
        for(int i=0;i<ny;i++) for(int j=0;j<nx;j++)
            visible[index_of(j,i,width)]=(j*16<width && i*16<height);
        for(fixture_scene=1;fixture_scene<=17;fixture_scene++) {
            Image old;
            for(fixture_frame=0;fixture_frame<=2;fixture_frame++) {
                if(fixture_frame)
                    check(fread(real_input.data(),384,n,stdin)==size_t(n),"fixture source");
                check(fread(observed.data(),272,n,stdin)==size_t(n),"fixture records");
                run(height,fixture_frame?SEARCH:KEY,old);
            }
        }
    }
    check(fgetc(stdin)==EOF,"unexpected fixture data");
}
int main(int argc,char** argv) {
    if(argc==2 && !strcmp(argv[1],"--fixtures")) {
        read_fixtures(); d.final(); return 0;
    }
    printf("height,mode,threshold,blocks,pairs,backing_reads,writes,replayed,src_rows,candidate_columns,nonzero_vectors,held_cycles,concurrent_rw,parity_conflicts,source_preemptions,first_result,cycles,interrupted,time_at_83_333MHz_ms\n");
    Image last;
    for(int h:{360,480}) {
        run(h,KEY,last); run(h,SEARCH,last); run(h,STALL,last);
        run(h,CENTER,last); run(h,TIE,last); run(h,ABORT,last);
        run(h,KEY,last); run(h,SEARCH,last);
    }
    d.final();
    fprintf(stderr,"PASS two sizes, complete records, selector and interrupted restart\n");
}
