// Exercise single-port bank conflicts, idle gaps and bounded prefetch.
// Contents are arbitrary across all 128 input bits, including padding.
#include "Vlast_ram.h"
#include <array>
#include <cstdint>
#include <cstdio>
#include <random>
#include <stdexcept>
#include <vector>
using Word = std::array<uint32_t,4>;
static void check(bool good,const char *why) {if (!good) throw std::runtime_error(why);}
static uint64_t num_reads=0,num_writes=0,simultaneous=0,held=0;
static std::mt19937 gen(20261221);
static Vlast_ram m;
static void tick() {
    m.clk=0;m.eval();m.clk=1;m.eval();
}
static void reset(bool key,bool small) {
    m.key=key; m.small_frame=small; m.frame_reset=1;
    m.wr_valid=0; m.rd_ready=0; tick();
    m.frame_reset=0;
}
static void frame(bool key,bool small,int mode,std::vector<Word>& last,bool partial=false) {
    reset(key,small);
    const int n=(small ? 960 : 1792)*17;
    const int target=partial ? n*3/5 : n;
    std::vector<Word> next(n);
    for(auto& x:next) for(auto& y:x) y=gen();
    bool reading=false;
    int r=0,w=0,cycles=0;
    while(w<target || (!key && r<target)) {
        if (++cycles>15*n) throw std::runtime_error("timeout");
        // mode 1 mimics the block scheduler. Mode 2 makes writes lag,
        // allowing prefetch to compete for the same LRAM/EBR parity.
        bool read_allowed = mode != 1 || r/17 <= w/17 + 1;
        bool write_allowed = key || (mode == 0 ? r==n : mode == 2 ? w<r : w/17<r/17);
        m.rd_ready = !key && r<n && read_allowed && (mode==0 || gen()%9<6);
        m.wr_valid = w<target && write_allowed && (mode==0 || gen()%7<4);
        if(m.wr_valid) for(int i=0;i<4;i++) m.wr_data[i]=next[w][i];
        m.clk=0;m.eval();
        if (reading) check(m.rd_valid,"ready-low dropped a pending response");
        if (m.rd_valid) {
            check(!key && r<n,"unexpected response");
            for(int i=0;i<4;i++)check(m.rd_data[i]==last.at(r)[i],"old sample mismatch");
            if(!m.rd_ready) ++held;
        }
        reading = m.rd_valid && !m.rd_ready;
        bool take=m.rd_ready && m.rd_valid;
        bool put=m.wr_valid && m.wr_ready;
        if (take) {++r;++num_reads;}
        if (put) {++w;++num_writes;}
        if (put&&take) ++simultaneous;
        check(!m.drained,"early completion");
        m.clk=1;m.eval();
    }
    if(partial) return;
    m.rd_ready=1; m.wr_valid=0;
    tick();
    check(!m.rd_valid && !m.wr_ready && m.drained,"did not drain");
    if(!key && !mode) check(cycles==2*n+4,"avoidable bubble in full-rate path");
    printf("PASS %d words key=%d mode=%d cycles=%d\n",n,int(key),mode,cycles);
    last.swap(next);
}
int main(){
    std::vector<Word> last;
    for(bool small:{true,false}){
        frame(true,small,0,last);
        frame(false,small,0,last);
        for(int j=0;j<6;++j)frame(false,small,1+j%2,last);
        frame(false,small,2,last,true);
        frame(true,small,1,last);
        frame(false,small,0,last);
    }
    m.final();
    printf("PASS reads=%llu writes=%llu simultaneous=%llu held=%llu\n",
           (unsigned long long) num_reads,(unsigned long long)num_writes,
           (unsigned long long)simultaneous,(unsigned long long)held);
}
