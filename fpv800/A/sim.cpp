#include "Vfpv_a.h"
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <vector>
#include <stdexcept>
#include <algorithm>

static std::vector<uint32_t> tile(std::vector<uint8_t> const& f, int w, int h) {
    std::vector<uint32_t> words;
    for (int sy=0;sy<h;sy+=64) for (int sx=0;sx<w;sx+=64) for(int b=0;b<16;++b) {
        int x=sx+(b&1)*16+(b&4)*8;
        int y=sy+(b&2)*8+(b&8)*4;
        for(int p=0;p<3;++p) {
            int s=p?2:1;
            int off=p ? w*h+(p-1)*w*h/4 : 0;
            for(int j=y/s;j<(y+16)/s;++j) for(int i=x/s;i<(x+16)/s;i+=4) {
                uint32_t word=0;
                for(int k=0;k<4;++k) {
                    uint8_t z=i+k<w/s && j<h/s ? f[off+j*(w/s)+i+k] : 128;
                    word|=uint32_t(z)<<(8*k);
                }
                words.push_back(word);
            }
        }
    }
    return words;
}

int main(int argc,char**argv) {
    if(argc!=7) return 1;
    int w=atoi(argv[2]), h=atoi(argv[3]), budget=atoi(argv[4]), q=atoi(argv[5]);
    int n=((w+63)/64)*((h+63)/64)*16;
    if(w<320 || h<240 || w%2 || h%2 || w>1920 || h>1080 || budget<100 ||
       budget*1024LL/n>65534 || (q!=120 && q!=160)) return 2;
    FILE *in=fopen(argv[1],"rb"), *out=fopen(argv[6],"wb");
    if (!in || !out) return 3;
    Vfpv_a a;
    a.coarse=(q==160);
    a.sb_end_x=(w-1)/64; a.sb_end_y=(h-1)/64;
    a.blocks=n; a.budget=budget; a.rate_step=(budget*1024+n/2)/n;
    a.source_good=1; a.byte_ready=1; a.reset=1; a.pixel_valid=0; a.source_valid=0;
    auto eval=[&]{ a.clk=0; a.eval(); a.clk=1; a.eval(); };
    for(int i=0;i<8;++i)eval();
    a.reset=0;
    std::vector<uint8_t> f(w*h*3/2);
    size_t got;
    while((got=fread(f.data(),1,f.size(),in))) {
        if(got!=f.size()) return 4;
        auto words=tile(f,w,h);
        if(words.size()!=n*96u) return 5;
        std::vector<uint8_t> v;
        uint32_t t=0,first=0,cursor=0;
        while(++t<20000000) {
            a.pixel_valid=(cursor<words.size());
            a.source_valid=!a.pixel_valid;
            a.pixel_x=cursor%96; a.pixel_y=(cursor/96)&2047;
            a.pixel_plane=(a.pixel_x<64?0:a.pixel_x<80?1:2);
            a.pixel_data=a.pixel_valid ? words[cursor] : 0;
            a.clk=0; a.eval();
            if(a.pixel_valid && a.pixel_ready) ++cursor;
            bool last=a.byte_valid && a.byte_last;
            if(a.byte_valid) {
                if(a.byte_abort || !a.byte_key || bool(a.byte_first)!=v.empty())return 6;
                if(v.empty())first=t;
                v.push_back(a.byte_data);
            }
            if(last && (!a.source_ready || cursor!=words.size())) return 7;
            a.clk=1; a.eval();
            if(last)break;
        }
        if(t>=20000000)return 8;
        uint32_t meta[]={uint32_t(v.size()),t,first};
        if(fwrite(meta,4,3,out)!=3 || fwrite(v.data(),1,v.size(),out)!=v.size()) return 9;
    }
    a.final();
    return ferror(in) || fclose(out);
}
