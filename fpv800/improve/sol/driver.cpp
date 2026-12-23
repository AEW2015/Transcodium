// Streaming batch, one control pair + packed I420 frame per picture.
// Same 160 cycles/block source offer as ready LPC7 with 64 DWORD spacers.
#include "Vcore.h"
#include <cstdint>
#include <cstdio>
#include <cmath>
#include <cstdlib>
#include <deque>
#include <algorithm>
#include <cstring>
#include <vector>
using Bytes=std::vector<uint8_t>;
using Word=unsigned __int128;
int main(int argc,char **argv) {
    constexpr int w=854,h=480,n=1792;
    Bytes src(w*h*3/2),pixels(n*384,128);
    Verilated::commandArgs(argc,argv);
    Vcore d;
    if(argc!=4 || atoi(argv[1])<0 || atoi(argv[1])>15) return 9;
    d.cost_code=atoi(argv[1]);d.aq_mode=atoi(argv[2]);const unsigned width=atoi(argv[3]); if(width!=9&&width!=11)return 20;
    unsigned frame=0;
    int xs[]={0,-1,1,0,0,-1,1,-1,1,-2,2},ys[]={0,0,0,-1,1,-1,-1,1,1,0,0};
    std::vector<Word> last(n*17),next(n*17);
    auto index=[](int x,int y){
        return (y/4*14+x/4)*16+(x&1)+((y&1)<<1)+((x&2)<<1)+((y&2)<<2);
    };
    FILE *record=getenv("RECORDS")?fopen(getenv("RECORDS"),"wb"):nullptr;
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
        std::deque<unsigned> fifo;
        unsigned searches=0,retired=0,columns=0,maxdepth=0,pressure=0;
        uint32_t counts[5]={};
        double sum_bits[5]={};
        std::vector<unsigned> classes;
        int current=-1;
        std::deque<unsigned> expected;
        unsigned picked[2]={},far[4]={},offset4=0,matched=0;
        unsigned target=0,dispatched=0,cnt_c=0,cnt_p=0,omitted=0,funds=0;
        while (++t<3000000) {
            d.pixel_valid=i<n&&!pad;d.block_index=i;
            if(d.pixel_valid)memcpy(&d.pixel_data,pixels.data()+384*i+4*d.word_index,4);
            d.clk=0;d.eval();
            if(d.invalid || (d.byte_valid&&d.byte_abort))return 4;
            bool take=d.pixel_valid&&d.pixel_ready;
            columns+=d.search_column;
            if(d.dispatch) {
                int x=dispatched/16%14*4+(dispatched&1)+((dispatched>>1)&2);
                int y=dispatched/(14*16)*4+((dispatched>>1)&1)+((dispatched>>2)&2);
                if(d.center!=(x>=8&&x<48&&y>=8&&y<24) || d.padding!=(x>=54||y>=30))return 16;
                if(d.omit&&!d.padding)return 17;
                cnt_c+=d.center;cnt_p+=d.padding;omitted+=d.omit;
                funds+=d.budget_step;dispatched++;
            }
            if(d.search) {
                searches++;
                if(columns!=16*width*searches) return 10;
                fifo.push_back(d.search_record);
                maxdepth=std::max<unsigned>(maxdepth,fifo.size());
                pressure+=d.pressure;
                int x=d.search_record&15,p=(d.search_record>>4)&15;
                if(x>=int(width)||p>=int(width))return 21;
                int bx=(d.search_record>>15)&63, by=(d.search_record>>10)&31;
                if(index(bx,by)!=int(searches)-1)return 22;
                int rx=bx+xs[x],ry=by+ys[x];
                if(x && (bx>=54||by>=30||rx<0||ry<0||rx*16+std::min(16,w-bx*16)>w||ry>=30))return 23;
                expected.push_back(index(rx,ry));
                if(x>=9)picked[x-9]++;
                int dx=abs(xs[x]-xs[p]),dy=abs(ys[x]-ys[p]);
                if(dx>=3 && x)far[2*(dx-3)+(xs[x]>xs[p])]++;
                int c=!x?0:x==p?1:std::max(dx,dy)>1?4:dx&&dy?3:2;
                counts[c]++;
                classes.push_back(c);
            }
            if(d.entropy_mv && d.code!=255) {
                if(fifo.empty() || fifo.front()!=d.entropy_record) {
                    fprintf(stderr,"frame %u block %u search vs actual syntax %06x != %06x\n",
                        frame,retired,fifo.empty()?0xffffffffu:fifo.front(),d.entropy_record);
                    return 11;
                }
                fifo.pop_front();retired++;
            }
            if(d.cdf_fire && d.code!=255) {
                int a=d.cdf_address;
                if(a==575)offset4++;
                if((a>=538 && a<=541)||(a>=550 && a<=575)) {
                    if(a==538||a==539||a==540||a==550||a==551) current++;
                    if(current<0 || current>=int(classes.size()) || !d.cdf_width) return 12;
                    sum_bits[classes[current]]+=15-std::log2(d.cdf_width);
                }
            }
            if(d.rd_fire) {
                if(expected.empty())return 24;
                Word v;
                memcpy(&v,&d.rd_data[0],16);
                if(v!=last.at(17*expected.front()+r%17))return 25;
                if(r%17==16){expected.pop_front();matched++;}
                ++r;
            }
            if(d.wr_fire) {
                Word value;
                memcpy(&value,&d.wr_data[0],16);
                digest=(digest<<1)^((digest>>127)?0x87:0)^value;
                next.at(written++)=value;
            }
            target=d.target;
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
        if(!expected.empty()||matched!=searches||far[0]+far[1]+far[2]+far[3]!=offset4)return 26;
        last.swap(next);
        if(record&&fwrite(last.data(),16,n*17,record)!=n*17)return 27;
        if(cnt_c!=640||cnt_p!=172||dispatched!=1792||funds!=target||funds>12836736){fprintf(stderr,"cnt %u %u %u funds %u target %u\n",cnt_c,cnt_p,dispatched,funds,target);return 18;}
        if(omitted!=0 && omitted!=172)return 19;
        uint32_t out[]={uint32_t(bytes.size()),t,first,d.key,r*16,written*16};
        if(fwrite(out,4,6,stdout)!=6||fwrite(&digest,1,16,stdout)!=16||
           fwrite(bytes.data(),1,bytes.size(),stdout)!=bytes.size()||fflush(stdout))return 8;
        if(retired!=searches || searches!=((!d.key && d.code!=255)?n:0) || current+1!=int(searches) || !fifo.empty()) return 13;
        fprintf(stderr,"%u,%u,%u,%u,%u",frame,searches,columns,maxdepth,pressure);
        for(int j=0;j<5;j++)fprintf(stderr,",%u,%.6f",counts[j],sum_bits[j]);
        fprintf(stderr,",%u,%u,%u,%u,%u,%u,%u,%u,%u,%u\n",funds,omitted,picked[0],picked[1],far[0],far[1],far[2],far[3],offset4,matched);
        frame++;
    }
    d.final();
    if(record&&fclose(record))return 28;
    return ferror(stdin)||!frame;
}
