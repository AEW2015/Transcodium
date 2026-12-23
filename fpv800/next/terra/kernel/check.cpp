// Real reconstructed patches from the in-loop H testbench. No generated input.
#include "Vcdef8.h"
#include "verilated.h"
#include "port.hpp"
#include <cstdio>
#include <vector>
#include "cdef.hpp"
using namespace directional;
using namespace dram_sim;
static Vcdef8 dut;
static void low(){dut.clk=0;dut.eval();}
static void high(){dut.clk=1;dut.eval();}
static void reset(){
    dut.reset=1;dut.start=0;dut.take=0;dut.col_valid=0;
    low();high();low();high();dut.reset=0;low();
    require(dut.ready&&!dut.valid,"reset did not flush kernel");
}
static vector<int> raster(const Picture& pic){
    vector<int> frame(W*H);
    for(int b=0;b<Blocks;b++){
        int X=unpack_x(b)*16,Y=unpack_y(b)*16;
        for(int x=0;x<16;x++)for(int y=0;y<16;y++)
            frame[(Y+y)*W+X+x]=reinterpret_cast<const uint8_t*>(&pic[b*17+x])[y];
    }
    return frame;
}
static Picture read_picture(const char* path) {
    ifstream src(path,ios::binary);Picture pic(17*Blocks);
    src.read(reinterpret_cast<char*>(pic.data()),pic.size()*16);
    require(src&&src.get()==EOF,"bad input picture");
    return pic;
}
static uint64_t total_ticks=0,held=0,idles=0,patches=0,eligible=0,zero_gap=0,nominal=0,borders=0;
static void column(const vector<int>& values,int x,int y){
    for(int i=0;i<4;i++)dut.col[i]=0;
    for(int r=0;r<12;r++){
        int X=x-2,Y=y+r-2;
        U val=(X<0||X>=W||Y<0||Y>=H)?256:values[Y*W+X];
        int pos=r*9,word=pos>>5,shift=pos&31;
        dut.col[word]|=val<<shift;
        if(shift>23)dut.col[word+1]|=val>>(32-shift);
    }
}
static void patch(const vector<int>& input,const vector<int>& result,int X,int Y,int preset,bool stalls,bool abort_midway=false){
    require(dut.ready&&!dut.valid,"kernel not idle");
    auto dv=direction(&input[Y*W+X]);
    int strength=preset>>2,sec=preset&3;
    if(sec==3)sec=4;
    int adj=dv.second?(strength*(4+min(12,ilog(dv.second>>6)))+8)>>4:0;
    dut.level=strength;dut.secondary=sec;
    dut.start=1;dut.col_valid=0;dut.take=1;low();high();low();dut.start=0;
    int i=0,o=0,elapsed=1;
    bool stalled=false;int hold_pixel=0,hold_idx=0;
    while(o<64) {
        if(++elapsed>500)throw runtime_error("CDEF kernel timeout");
        if(abort_midway&&elapsed==145){reset();return;}
        dut.col_valid=i<12 && (!stalls || rng()%4!=1);
        if(!abort_midway&&i<12&&!dut.col_valid)idles++;
        if(dut.col_valid)column(input,X+i,Y);
        dut.take=!stalls || rng()%3;
        low();
        if(stalled)require(dut.valid&&dut.index==hold_idx&&dut.pixel==hold_pixel,"changed under output stall");
        if(dut.col_valid&&dut.col_ready)++i;
        if(dut.valid){
            require(i==12,"output before final input");
            require(dut.index==o,"out of order");
            int v=result[(Y+o/8)*W+X+o%8];
            if(v!=dut.pixel || dv.first!=dut.direction || adj!=dut.adjusted){
                fprintf(stderr,"ERROR idx=%d x=%d y=%d out=%d expected=%d dir=%d exp_dir=%d adj=%d exp_adj=%d\n",
                    o,X,Y,int(dut.pixel),v,int(dut.direction),dv.first,int(dut.adjusted),adj);
                throw runtime_error("CDEF mismatch");
            }
            if(dut.take)++o;
            else if(!abort_midway)++held;
        }
        stalled=dut.valid&&!dut.take;
        hold_pixel=dut.pixel;hold_idx=dut.index;
        high();
    }
    low();
    require(dut.ready&&!dut.valid,"missing done");
    if(!stalls){
        if(nominal)require(elapsed==int(nominal),"variable no-stall time");
        else nominal=elapsed;
        zero_gap++;
    }
    patches++;
    borders+=(X==0||Y==0||X+8==W||Y+8==H);
    total_ticks+=elapsed;
}
int main(int argc,char**argv){
    require(argc>3 && !(argc%2),"usage: preset raw.last filtered ...");
    Verilated::commandArgs(argc,argv);reset();preset=atoi(argv[1]);
    for(int i=2;i<argc;i+=2){
        auto raw=read_picture(argv[i]),actual=read_picture(argv[i+1]);
        vector<bool> all(Blocks,false);prepare(raw,all);
        auto src=raster(raw),reference=raster(filtered);
        if(i==2)patch(src,reference,0,0,preset,true,true);
        for(int b=0;b<Blocks;b++){
            int X=16*unpack_x(b),Y=16*unpack_y(b);
            bool unchanged=equal(actual.begin()+17*b,actual.begin()+17*(b+1),raw.begin()+17*b);
            bool active=equal(actual.begin()+17*b,actual.begin()+17*(b+1),filtered.begin()+17*b);
            require(unchanged||active,"filtered reference inconsistent with AV1 skip boundary");
            eligible+=active&&!unchanged;
            for(int y:{0,8})for(int x:{0,8})
                patch(src,reference,X+x,Y+y,preset,patches%4!=0);
        }
    }
    printf("{\"frames\":%d,\"preset\":%d,\"patches\":%llu,\"pixels\":%llu,\"changed_blocks16\":%llu,\"border_patches\":%llu,\"nominal_cycles\":%llu,\"unstalled\":%llu,\"total_cycles\":%llu,\"input_gaps\":%llu,\"output_stalls\":%llu}\n",
        (argc-2)/2,preset,(unsigned long long)patches,(unsigned long long)patches*64,
        (unsigned long long)eligible,(unsigned long long)borders,(unsigned long long)nominal,(unsigned long long)zero_gap,
        (unsigned long long)total_ticks,(unsigned long long)idles,(unsigned long long)held);
}
