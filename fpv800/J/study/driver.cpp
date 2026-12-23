// B-style functional batch driver. Prediction and all reference reads and
// writes, including the stripe boundary, use the unmodified mapped J RTL.
#include "Vcore.h"
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>
using Bytes=std::vector<uint8_t>;
int main(int argc,char **argv) {
    if(argc!=4) return 1;
    FILE *in=fopen(argv[1],"rb"), *tiles=fopen(argv[2],"wb"), *records=fopen(argv[3],"wb");
    if(!in || !tiles || !records) return 2;
    constexpr int w=960,h=540,n=2160;
    Bytes src(w*h*3/2), pixels(n*384,128);
    Vcore d;
    size_t got;
    unsigned frame=0;
    while((got=fread(src.data(),1,src.size(),in))) {
        if(got!=src.size()) return 3;
        int b=0;
        for(int sy=0;sy<576;sy+=64) for(int sx=0;sx<w;sx+=64) for(int i=0;i<16;i++,b++) {
            int x=sx+(i&1)*16+(i&4)*8, y=sy+(i&2)*8+(i&8)*4;
            for(int p=0;p<3;p++) {
                int s=p?2:1, side=16/s, offset=p?w*h+(p-1)*w*h/4:0;
                int dest=384*b+(p?256+64*(p-1):0);
                for(int row=0;row<side && y/s+row<h/s;row++)
                    memcpy(pixels.data()+dest+row*side,src.data()+offset+(y/s+row)*w/s+x/s,side);
            }
        }
        d.key=frame%30==0;
        d.reset=1; d.pixel_valid=0; d.word_index=0;
        for(int i=0;i<4;i++){d.clk=0; d.eval(); d.clk=1; d.eval();}
        d.reset=0;
        unsigned t=0,r=0,written=0,first=0,i=0;
        Bytes bytes;
        while (++t<3000000) {
            d.pixel_valid=i<n; d.block_index=i;
            if(d.pixel_valid) memcpy(&d.pixel_data,pixels.data()+384*i+4*d.word_index,4);
            d.clk=0;d.eval();
            if(d.invalid || (d.byte_valid && d.byte_abort)) return 4;
            bool take=d.pixel_valid && d.pixel_ready;
            r+=d.rd_fire;
            if(d.wr_fire) {
                if(fwrite(&d.wr_data[0],1,16,records)!=16) return 5;
                written++;
            }
            bool finish=d.byte_valid && d.byte_last;
            if(d.byte_valid) {
                if(!first) first=t;
                bytes.push_back(d.byte_data);
            }
            if(finish && (!d.complete || !d.drained)) return 6;
            d.clk=1;d.eval();
            if(take) {
                if(d.word_index==95){d.word_index=0; i++;}
                else d.word_index++;
            }
            if(finish) break;
        }
        if(t>=3000000 || i!=n || written!=n*17 || r!=(d.key?0:n*17) ||
           bytes.empty() || bytes.size()>8192) return 7;
        uint32_t header[]={uint32_t(bytes.size()),t,first,d.key,r*16,written*16};
        if(fwrite(header,4,6,tiles)!=6 || fwrite(bytes.data(),1,bytes.size(),tiles)!=bytes.size()) return 8;
        ++frame;
        if(!(frame%30)) fprintf(stderr,"frame %u done\n",frame);
    }
    d.final();
    return ferror(in)||fclose(tiles)||fclose(records)||!frame;
}
