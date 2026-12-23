#include "Vcompare.h"
#include <cstdio>
#include <cstdint>
#include <cstdlib>
static unsigned seed=0x9843e71;
static unsigned rnd(){seed^=seed<<13;seed^=seed>>17;seed^=seed<<5;return seed;}
int main(int argc,char**argv) {
    Verilated::commandArgs(argc,argv);
    Vcompare q;
    auto tick=[&](){q.clk=1;q.eval();q.clk=0;q.eval();};
    unsigned accepted=0,issued=0,full=0,empty=0,forward=0,bypass=0,direct=0,bytes=0,stalls=0;
    unsigned aborted=0,finished=0,clocks=0;
    for(int run=0;run<56;run++) {
        q.reset=1;q.mode_valid=0;q.token_valid=0;q.start_valid=0;q.finish=0;q.byte_ready=0;
        tick();tick();q.reset=0;q.start_valid=1;q.eval();
        if(!q.start_ready)return 1;
        tick();q.start_valid=0;
        unsigned target=1024+run*7,submitted=0,used=0;
        bool exit=false;
        for(int t=0;t<100000;t++){
            int pattern=run<16?0:1+(run-16)/8;
            if(!q.token_valid && !q.mode_valid && submitted<target && (pattern!=1 || rnd()%20==0)){
                if(pattern==4 || (pattern!=2 && rnd()%5==0)) {
                    q.token_valid=1;
                    q.mode_address=rnd()%2;
                    q.mode_symbol=rnd()%2;
                } else {
                    q.mode_valid=1;
                    int id=pattern==2?0:rnd()%9;
                    int addr[]={538,541,556,560,561,566,544,555,574};
                    int top[]={1,1,3,1,10,3,1,1,3};
                    q.mode_address=addr[id];q.mode_max=top[id];q.mode_symbol=rnd()%(top[id]+1);
                }
            }
            q.byte_ready=pattern==0?1:(pattern==3?(t%150<32):rnd()%3!=0);
            q.finish=submitted==target;
            q.eval();
            bool take=(q.token_valid&&q.token_ready)||(q.mode_valid&&q.mode_ready);
            if(take!=bool(q.push))return 2;
            unsigned abort_after[]={0,1,2,3,19,64,128,400};
            if((run<8 && submitted==abort_after[run]) || (run>=8 && run<16 && t==500+120*(run-8))) {aborted++;exit=true;break;}
            clocks++;
            full+=q.full;empty+=q.empty;bypass+=q.bypass;forward+=q.forwarding;
            direct+=q.direct_read;issued+=q.pop;used+=q.pop;
            stalls+=q.byte_valid&&!q.byte_ready;bytes+=q.byte_valid&&q.byte_ready;
            if(q.done){
                if(used!=target || submitted!=target)return 3;
                finished++;exit=true;break;
            }
            tick();
            if(take){q.token_valid=q.mode_valid=0;submitted++;accepted++;}
        }
        if(!exit)return 4;
    }
    q.final();
    if(!stalls||!full||bypass<1000||!forward||!direct||finished!=40||aborted!=16||accepted<=issued)return 5;
    printf("PASS seed=09843e71 tiles=%u aborted=%u clocks=%u accepted=%u issued=%u full=%u empty=%u first_word=%u cdf_forward=%u direct=%u bytes=%u stalls=%u\n",
      finished,aborted,clocks,accepted,issued,full,empty,bypass,forward,direct,bytes,stalls);
}
