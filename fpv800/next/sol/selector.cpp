// Independent full-frame predictor oracle. There are no circular addresses
// and no mask formula here. Above-right is eligible iff already traversed.
#include "Vselector.h"
#include <array>
#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <cstdio>
struct Block { int id=-1; bool is_new=false; };
struct Prediction { int pred=0; bool near=false, two=false; };
static Vselector q;
static Block frame[32][56];
static unsigned seed=0xc67de83a, blocks=0, restarts=0, held=0, stalls=0, read_columns=0, cycles=0;
static unsigned rng() {seed^=seed<<13;seed^=seed>>17;seed^=seed<<5;return seed;}
static void tick() {q.clk=1;q.eval();q.clk=0;q.eval();cycles++;}
#define check(condition) do { if(!(condition)){fprintf(stderr,"failed at %d pos %u,%u block %u cycles %u: %s\n",__LINE__,unsigned(q.x),unsigned(q.y),blocks,cycles,#condition);std::exit(1);} } while(0)
static void reset() {
    q.reset=1;q.eval();check(!q.start_ready&&!q.ref_ready&&!q.src_ready&&!q.result_valid);
    tick();q.start_valid=q.src_valid=q.ref_valid=q.result_ready=0;q.reset=0;q.eval();
    check(q.start_ready);for(auto& row:frame) for(auto& b:row)b=Block{};
}
static Prediction predict(int x,int y,int cols) {
    const int ox[]={0,-1,1,-1,0,-2},oy[]={-1,0,-1,-1,-2,0},weight[]={4,4,1,1,2,2};
    int votes[9]={},first[3]={-1,-1,-1},distinct=0;
    Prediction p;
    for(int i=0;i<6;i++) {
        int xx=x+ox[i],yy=y+oy[i];
        if(xx<0||xx>=cols||yy<0||frame[yy][xx].id<0)continue;
        auto b=frame[yy][xx];
        if(!votes[b.id])distinct++;
        votes[b.id]+=weight[i];
        if(i<3){first[i]=b.id;p.near|=b.is_new;}
    }
    int best=-1;
    for(int id:first)if(id>=0&&votes[id]>best){p.pred=id;best=votes[id];}
    p.two=distinct>=2;
    return p;
}
static int price(int mv,Prediction p) {
    if(!mv)return 0;
    if(mv==p.pred)return 1;
    const int ox[]={0,-1,1,0,0,-1,1,-1,1},oy[]={0,0,0,-1,1,-1,-1,1,1};
    int dx=std::abs(ox[mv]-ox[p.pred]),dy=std::abs(oy[mv]-oy[p.pred]);
    return 6+3*(dx&&dy)+3*(dx==2)+3*(dy==2)+(!p.near)+p.two;
}
int main(int argc,char**argv) {
    Verilated::commandArgs(argc,argv);
    q.clk=0;reset();
    // First ten aborts include source, shadow read, candidate, drain and HOLD.
    const int abort_at[]={1,3,9,15,17,35,66,160,165,169};
    unsigned seen[9]={},hit[16]={},codes[16]={},forced=0,cut=0,extreme=0,exact=0;
    for(int iter=0;iter<18;iter++) {
        int w=iter%2?854:640,h=iter%2?480:360,cols=(w+63)/64*4,rows=(h+63)/64*4;
        reset();bool abort=false;
        for(int t=0;t<cols*rows&&!abort;t++) {
            int x=t/16%(cols/4)*4+(t&1)+((t>>1)&2);
            int y=t/(cols*4)*4+((t>>1)&1)+((t>>2)&2);
            Prediction p=predict(x,y,cols);
            int width=x==53?6:16,height=h==360&&y==22?8:16;
            bool visible=x*16<w&&y*16<h,l=visible&&x>0,r=visible&&(x+1)*16+width<=w,
                u=visible&&y>0,d=visible&&(y+1)*16+height<=h;
            int mask=1|(l<<1)|(r<<2)|(u<<3)|(d<<4)|((l&&u)<<5)|((r&&u)<<6)|((l&&d)<<7)|((r&&d)<<8);
            int code=rng()%16,pressure=rng()%16,gain=(rng()%10==0)?255:rng()%10;
            int mode=rng()%8;
            if(mode==0){code=0;gain=4;}
            if(mode==1){code=15;pressure=15;gain=0;}
            int trial=iter<10&&t==51?abort_at[iter]:0;
            q.x=x;q.y=y;q.cols=cols;q.legal=mask;q.visible_cols=width;q.visible_rows=height;
            q.cost_code=code;q.rate_hint=pressure;q.min_gain_per_sample=gain;
            q.start_valid=1;check(q.start_ready);tick();q.start_valid=0;
            uint8_t s[16][16];
            for(auto& row:s)for(auto& val:row)val=mode<2?0:rng()%256;
            int sums[9]={},which=rng()%9;
            int age=1;
            auto advance=[&]() {
                if(trial && age++==trial) {abort=true;restarts++;reset();return;}
                // Inputs sampled only once on accepted start.
                q.rate_hint=rng()%16;q.cost_code=rng()%16;q.min_gain_per_sample=rng()%256;
                q.legal=0;q.visible_cols=0;q.visible_rows=0;
                tick();
            };
            for(int y0=0;y0<16&&!abort;y0++) {
                if(!trial&&rng()%7==0){q.src_valid=0;advance();stalls++;}
                check(q.src_ready && !q.ref_ready);
                memcpy(&q.src_row[0],s[y0],16);
                q.src_valid=1;advance();
            }
            q.src_valid=0;
            for(int j=0;j<144&&!abort;j++) {
                int id=j/16,c=j%16;
                check(q.pred==p.pred && q.have_two==p.two && q.near_new==p.near);
                if(!trial&&rng()%5==0){q.ref_valid=0;advance();stalls++;}
                check(q.ref_ready && q.candidate==id && q.column==c);
                uint8_t data[16];
                for(int i=0;i<16;i++) {
                    uint8_t v=mode==0?(id==0?4:0):mode==1?255:mode==2?rng():id==which?s[i][c]:rng();
                    data[i]=v;
                    if(c<width&&i<height)sums[id]+=std::abs(int(v)-int(s[i][c]));
                }
                memcpy(&q.ref_column[0],data,16);
                q.ref_valid=1;advance();read_columns++;
            }
            q.ref_valid=0;
            if(abort)continue;
            int cooldown=0;
            while(!abort&&!q.result_valid){check(++cooldown<=7);advance();}
            if(abort)continue;
            check(cooldown==7);
            int best=0,minraw=sums[0],cost=sums[0];
            for(int i=1;i<=8;i++)if(mask&(1<<i)) {
                int ci=sums[i]+code*(16+2*pressure)*price(i,p);
                extreme+=(ci>65535);
                if(ci<cost){cost=ci;best=i;}
                minraw=std::min(minraw,sums[i]);
            }
            if(cost+width*height*gain>sums[0]){cut+=(best!=0);best=0;}
            if(mode==0&&visible){check(best!=0);exact++;}
            if(!visible)forced++;
            for(int i=0,wait=trial?8:rng()%8;i<=wait&&!abort;i++) {
                check(q.result_valid&&q.selected==best&&q.selected_sad==sums[best]);
                check(q.baseline_sad==sums[0]&&q.best_sad==minraw);
                q.result_ready=i==wait;advance();held+=i<wait;
            }
            if(abort)continue;
            q.result_ready=0;
            check(!q.result_valid&&q.start_ready);
            frame[y][x]={best,best!=0&&best!=p.pred};
            seen[best]++;hit[pressure]++;codes[code]++;blocks++;
        }
    }
    for(auto v:seen)check(v>0);
    for(auto v:hit)check(v>0);
    for(auto v:codes)check(v>0);
    check(restarts==10&&exact&&extreme&&cut&&forced);
    printf("PASS seed=c67de83a full_frames=8 committed=%u aborts=%u stalled_input=%u stalled_output=%u columns_incl_aborts=%u overflow_cases=%u exact_gain=%u forced_zero=%u gain_rejections=%u cycles=%u\n",
            blocks,restarts,stalls,held,read_columns,extreme,exact,forced,cut,cycles);
    q.final();
}
