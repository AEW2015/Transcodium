// Feed the exact packed coefficient transcript to D's original AV1 entropy
// RTL. Reproduce av1_tile_coeff_queue's 10->18 sign extension and zero rows.
#include "Vav1_fixed_tile.h"
#include <vector>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
int main(int argc,char **argv){
    if(argc!=8) return 1;
    const int w=atoi(argv[2]),h=atoi(argv[3]),q=atoi(argv[4]),period=atoi(argv[5]),count=atoi(argv[6]);
    const int cols=(w+63)/64, n=cols*((h+63)/64)*16;
    FILE *in=fopen(argv[1],"rb"), *out=fopen(argv[7],"wb");
    if(!in||!out) return 2;
    Vav1_fixed_tile d;
    std::vector<uint8_t> packed(n*18*10);
    d.coarse=q==160;
    for(int f=0;f<count;f++){
        if(fread(packed.data(),1,packed.size(),in)!=packed.size()) return 3;
        d.keyframe=(f%period)==0;
        d.reset=1;
        d.start_valid=d.block_valid=d.row_valid=d.finish=0;
        for(int k=0;k<4;k++){d.clk=0;d.eval();d.clk=1;d.eval();}
        d.reset=0;
        std::vector<uint8_t> tile;
        int block=0,row=-1,t=0;
        bool started=false, finish=false, last=false;
        while(++t<3000000 && !last){
            d.start_valid=!started;
            d.block_valid=started && row<0 && block<n;
            d.row_valid=row>=0 && row<32 && t%13!=4;
            int s=block&15, sb=block>>4;
            d.block_x=64*(sb%cols)+(s&1)*16+(s&4)*8;
            d.block_y=64*(sb/cols)+(s&2)*8+(s&8)*4;
            memset(&d.row_levels[0],0,36);
            if(d.row_valid && (row<=16 || row==24)){
                const uint8_t* p=packed.data()+180*block+10*(row==24 ? 17:row);
                for(int k=0;k<8;k++){
                    int r=k*10, dst=k*18, index=dst/32, shift=dst%32;
                    unsigned val=((p[r/8]|(p[r/8+1]<<8))>>(r%8))&1023;
                    if(val&512) val|=0x3fc00;
                    d.row_levels[index]|=val<<shift;
                    if(shift>14) d.row_levels[index+1]|=val>>(32-shift);
                }
            }
            d.finish=block==n && !finish;
            d.byte_ready=t%11>2;
            d.clk=0; d.eval();
            if(d.error) return 4;
            if(d.start_valid && d.start_ready) started=true;
            if(d.block_valid && d.block_ready) row=0;
            if(d.row_valid && d.row_ready) row++;
            if(d.block_done){
                if(row!=32) return 5;
                row=-1;block++;
            }
            if(d.finish && d.finish_ready) finish=true;
            if(d.byte_ready && d.byte_valid){tile.push_back(d.byte_data);last=d.byte_last;}
            d.clk=1;d.eval();
        }
        if(!last || !finish || block!=n || tile.empty()) return 6;
        uint32_t hdr[]={uint32_t(tile.size()),uint32_t(t)};
        if(fwrite(hdr,1,8,out)!=8 || fwrite(tile.data(),1,tile.size(),out)!=tile.size()) return 7;
    }
    d.final();
    if(fgetc(in)!=EOF) return 8;
    return ferror(in)||fclose(in)||fclose(out);
}
