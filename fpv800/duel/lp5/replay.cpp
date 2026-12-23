// Trace replay and directed checks on the independent timing front end.
#include "lp5.hpp"
#include <cstdio>
#include <string>
#include <stdexcept>
using lp5::Timing;
using lp5::tick;

static void check(bool ok, const char* message) {
    if(!ok) throw std::runtime_error(message);
}
static void command(tick ck,const char *op,unsigned bank,unsigned row) {
    std::printf("%llu,%s,%u,%u\n",(unsigned long long)ck,op,bank,row);
}
static void directed() {
    constexpr unsigned base=0x1000000;
    Timing r;
    check(r.submit(0,base,1,false)==4,"closed-bank read");
    check(r.submit(0,base,1,false)==5,"same-group read gap");
    check(r.submit(0,base,1,true)==5,"read to write");
    check(r.submit(0,base,1,false)==8,"write to read");
    check(r.stats.hits==3 && r.stats.misses==1,"row hits");
    Timing c;
    check(c.submit(0,base,1,false)==4,"first access");
    check(c.submit(0,base+32768,1,false)==9 && c.stats.conflicts==1,"open row replacement");
    check(c.stats.acts==2 && c.stats.pres==1,"row replacement commands");
    Timing burst, pair;
    check(burst.submit(0,base,64,true)==30,"aligned write");
    check(pair.submit(0,base,17,false)==11,"horizontal block pair");
    Timing f;
    check(!f.refreshing(324) && f.submit(324,base,1,false)==347,"near-refresh stall");
    check(f.stats.refs==1 && f.stats.ref_blocks==1,"refresh issue");
    check(f.refreshing(325) && f.refreshing(342) && !f.refreshing(343),"refresh interval");
    check(!f.refreshing(8000) && f.stats.refs==24,"idle refreshes");
    unsigned rejected=0;
    auto invalid=[&](unsigned at,unsigned addr,unsigned len) {
        try {f.submit(at,addr,len,false);} catch(const std::invalid_argument&){ ++rejected; }
    };
    invalid(8001,base+2,1); invalid(8001,base+4064,2); invalid(8001,base,0);
    invalid(8001,base,65); invalid(8001,0x40000000u,1); invalid(0,base,1);
    check(rejected==6,"address validation");
}
int main(int argc,char**argv) {
    directed();
    if(argc==1) return 0;
    FILE *input=std::fopen(argv[1],"r");
    check(input!=nullptr,"trace missing");
    char line[256];
    check(std::fgets(line,sizeof line,input)!=nullptr,"missing CSV header");
    Timing model;
    model.hook=command;
    std::puts("ck,op,bank,row");
    unsigned rows=0;
    while(std::fgets(line,sizeof line,input)){
        unsigned long long now,ready,lat;
        unsigned addr,len;
        char kind[8];
        check(std::sscanf(line,"%llu,%7[^,],%x,%u,%llu,%llu",&now,kind,&addr,&len,&ready,&lat)==6,
              "malformed trace");
        check(model.submit(now,addr,len,std::string(kind)=="write")==ready,"bad completion");
        check(ready-now==lat,"bad delay");
        ++rows;
    }
    std::fclose(input);
    check(rows>0,"empty trace");
}
