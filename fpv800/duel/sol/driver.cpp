// Streaming batch, one control pair + packed I420 frame per picture.
// Same 160 cycles/block source offer as ready LPC7 with 64 DWORD spacers.
#include "Vcore.h"
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>
using Bytes=std::vector<uint8_t>;
using Word=unsigned __int128;
int main(int argc,char **argv) {
    constexpr int w=854,h=480,n=1792;
    Bytes src(w*h*3/2),pixels(n*384,128);
    Verilated::commandArgs(argc,argv);
    Vcore d;
    unsigned frame=0;
    uint8_t header[2];
    while (size_t got=fread(header,1,2,stdin)) {
        if(got!=2||fread(src.data(),1,src.size(),stdin)!=src.size())return 1;
        int b=0;
        for(int sy=0;sy<h;sy+=64) for(int sx=0;sx<w;sx+=64) for(int i=0;i<16;i++,b++) {
            int x=sx+(i&1)*16+(i&4)*8,y=sy+(i&2)*8+(i&8)*4;
            if(x>=w||y>=h)continue;
            for(int p=0;p<3;p++) {
                int s=p?2:1, side=16/s, offset=p?w*h+(p-1)*w*h/4:0;
                int dest=384*b+(p?256+64*(p-1):0);
                for(int row=0;row<side&&y/s+row<h/s;row++)
                    memcpy(pixels.data()+dest+row*side,src.data()+offset+(y/s+row)*w/s+x/s,std::min(side,(w-x)/s));
            }
        }
        d.key=header[0];d.code=header[1];
        d.reset=1;d.pixel_valid=0;d.word_index=0;
        for(int i=0;i<4;i++){d.clk=0;d.eval();d.clk=1;d.eval();}
        d.reset=0;
        unsigned t=0,r=0,written=0,first=0,i=0,pad=0;
        Bytes bytes;
        Word digest=0;
        while (++t<3000000) {
            d.pixel_valid=i<n&&!pad;d.block_index=i;
            if(d.pixel_valid)memcpy(&d.pixel_data,pixels.data()+384*i+4*d.word_index,4);
            d.clk=0;d.eval();
            if(d.invalid || (d.byte_valid&&d.byte_abort))return 4;
            bool take=d.pixel_valid&&d.pixel_ready;
            r+=d.rd_fire;
            if(d.wr_fire) {
                Word value;
                memcpy(&value,&d.wr_data[0],16);
                digest=(digest<<1)^((digest>>127)?0x87:0)^value;
                written++;
            }
            bool finish=d.byte_valid&&d.byte_last;
            if(d.byte_valid) {
                if(!first)first=t;
                bytes.push_back(d.byte_data);
            }
            if(finish&&(!d.complete||!d.drained))return 6;
            d.clk=1;d.eval();
            if(pad)pad--;
            if(take) {
                if(d.word_index==95){d.word_index=0;i++;pad=64;}
                else d.word_index++;
            }
            if(finish)break;
        }
        if(t>=3000000||i!=n||written!=n*17||r!=(d.key?0:n*17)||bytes.empty()||bytes.size()>8192)return 7;
        uint32_t out[]={uint32_t(bytes.size()),t,first,d.key,r*16,written*16};
        if(fwrite(out,4,6,stdout)!=6||fwrite(&digest,1,16,stdout)!=16||
           fwrite(bytes.data(),1,bytes.size(),stdout)!=bytes.size()||fflush(stdout))return 8;
        frame++;
    }
    d.final();
    return ferror(stdin)||!frame;
}
