// Functional memory model for a 128-bit, ordered read/write DMA interface.
// Each frame is a transaction. The previous buffer becomes LAST only after
// the terminal byte and all replacement words have transferred.
#include "Vfpv_last.h"
#include <algorithm>
#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cstdint>
#include <stdexcept>
#include <vector>
using Bytes=std::vector<uint8_t>;
using Beat=std::array<uint8_t,16>;

int main(int argc,char **argv) {
    if (argc != 8) return 1;
    int w=atoi(argv[2]),h=atoi(argv[3]),fps=atoi(argv[4]),q=atoi(argv[5]),period=atoi(argv[6]);
    if (w<320 || w>1920 || h<240 || h>1080 || w%2 || h%2 || fps<10 || fps>60 ||
        (q!=120 && q!=160) || period<1) return 2;
    int cw=(w+63)/64*64,ch=(h+63)/64*64,n=cw*ch/256;
    FILE *in=fopen(argv[1],"rb"), *out=fopen(argv[7],"wb");
    const char *recon=getenv("B_RECON");
    FILE *rec=recon ? fopen(recon,"wb") : nullptr;
    if (!in || !out || (recon && !rec)) return 3;
    Bytes f(w*h*3/2), coded(cw*ch*3/2);
    std::vector<Beat> previous(17*n),current(17*n);
    Vfpv_last d;
    d.sb_x_last=cw/64-1; d.sb_y_last=ch/64-1;
    d.source_good=d.source_valid=d.byte_ready=d.available=d.wr_ready=1;
    d.rd_valid=d.row_valid=0;
    bool stalls=getenv("B_STALLS");
    int frame=0;
    size_t got;
    while ((got=fread(f.data(),1,f.size(),in))) {
        if (got!=f.size()) return 4;
        d.key=(frame%period==0);
        d.coarse=q==160;
        d.budget=100000/fps-64;
        d.step_q12=((d.budget-135)*4096+n/2)/n;
        unsigned reads=0,writes=0,t=0,first=0;
        d.reset=1; d.row_valid=d.rd_valid=0;
        for (int i=0;i<4;i++){d.clk=0;d.eval();d.clk=1;d.eval();}
        d.reset=0;
        Bytes data;
        int row=-1,x=0,y=0,p=0;
        bool rd_hold=false;
        auto pixel=[&](int xx,int yy){
            int s=p?2:1;
            int base=p ? w*h+(p-1)*w*h/4 : 0;
            return xx<w/s && yy<h/s ? f[base+yy*(w/s)+xx] : uint8_t(128);
        };
        while (++t<15000000) {
            d.rd_valid=!d.key && reads<previous.size() && (rd_hold || !stalls || t%5!=1);
            if (d.rd_valid) memcpy(&d.rd_data[0],previous[reads].data(),16);
            d.wr_ready=!stalls || t%8>2;
            d.byte_ready=!stalls || t%7>1;
            d.row_valid=row>=0;
            if (d.row_valid) {
                auto *dest=reinterpret_cast<uint8_t *>(&d.pixels[0]);
                if (!p) {
                    for (int i=0;i<16;i++) dest[i]=pixel(x+i,y+row);
                    if (++row==16) row=-1;
                } else {
                    int sum=32;
                    for(int i=0;i<8;i++) for(int j=0;j<8;j++) sum+=pixel(x/2+i,y/2+j);
                    dest[0]=uint8_t(sum/64);
                    row=-1;
                }
            }
            d.clk=0;d.eval();
            if (d.start) { row=0;x=d.block_x;y=d.block_y;p=d.plane; }
            rd_hold=d.rd_valid && !d.rd_ready;
            if (d.rd_ready && d.rd_valid) reads++;
            if (d.wr_valid && d.wr_ready) {
                if (writes>=current.size()) return 5;
                memcpy(current[writes++].data(),&d.wr_data[0],16);
            }
            bool last=d.byte_valid && d.byte_ready && d.byte_last;
            if(d.byte_valid && d.byte_ready){
                if (d.byte_abort) return 6;
                if (!first) first=t;
                data.push_back(d.byte_data);
            }
            d.clk=1;d.eval();
            if(last) break;
        }
        if (t>=15000000 || reads!=(d.key ? 0:previous.size()) || writes!=current.size()) {
            fprintf(stderr,"reference count failure %u %u %u\n",t,reads,writes);return 7;
        }
        uint32_t hdr[]={uint32_t(data.size()),t,first,d.key,reads*16,writes*16};
        if (fwrite(hdr,4,6,out)!=6 || fwrite(data.data(),1,data.size(),out)!=data.size()) return 8;
        if(rec) {
            int b=0;
            for(int sy=0;sy<ch;sy+=64) for(int sx=0;sx<cw;sx+=64) for(int sub=0;sub<16;sub++,b++) {
                int xx=sx+(sub&1)*16+(sub&4)*8,yy=sy+(sub&2)*8+(sub&8)*4;
                for(int i=0;i<16;i++) for(int j=0;j<16;j++)
                    coded[(yy+i)*cw+xx+j]=current[17*b+j][i];
                for(int uv=0;uv<2;uv++) for(int i=0;i<8;i++) for(int j=0;j<8;j++)
                    coded[cw*ch+uv*cw*ch/4+(yy/2+i)*cw/2+xx/2+j]=current[17*b+16][uv];
            }
            if(fwrite(coded.data(),1,coded.size(),rec)!=coded.size()) return 9;
        }
        previous.swap(current);
        ++frame;
    }
    d.final();
    return ferror(in)||fclose(out)||(rec&&fclose(rec));
}
