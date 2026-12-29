#include <verilated.h>
#include "Vcore13.h"
#include <cassert>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <array>
#include <cstdint>
#define check(x) do{if(!(x)){fprintf(stderr,"assertion line %d failed: %s\n", __LINE__,#x);abort();}}while(0)
int main(int argc,char** argv){
 Verilated::commandArgs(argc,argv);
 Vcore13 d;
 d.cap34=0;
 for(int k=1;k<argc;k++)if(strncmp(argv[k],"+budget33=",10)==0)d.cap34=atoi(argv[k]+10);
 check(d.cap34>0&&d.cap34<=10500);
 FILE* rec=fopen("feedback.yuv","wb");
 FILE* stream=fopen("stream.obu","wb");
 FILE* f=fopen("core.csv","w");check(f&&rec&&stream);
 fprintf(f,"frame,key,size,cycles,load,search,pred,feed,encode,balance,queue,room,map_bits,passes,wide,far,bypass\n");
 d.clk=0;d.start=0;d.hard_reset=1;d.input_valid=0;d.out_ready=0;
 for(int i=0;i<6;i++){d.clk=0;d.eval();d.clk=1;d.eval();if(i==3)d.hard_reset=0;}
 uint32_t r=1;
 bool stalls=getenv("STALL34");
 for(int n=0;n<30;n++){
  unsigned char data[115200],fb[122880];bool seen[7680]={};
  int phases[16]={};int i=0,j=0,t=0,first=0,last=0,key=-1,recon=0;
  check(fread(data,1,sizeof(data),stdin)==sizeof(data));

  for(;;t++){
   check(t<4800000);
   r=1664525*r+1013904223;
   d.clk=0;d.start=t==0;
   d.input_valid=i<7200&&(!stalls||(r&3));
   if(i<7200)memcpy(d.input_data.data(),data+i*16,16);
   d.out_ready=!stalls||(r&48);
   d.eval();
   if(t==0)check(d.ready&&d.frame_no==n);
   if(d.input_ready&&d.input_valid)i++;
   if(d.out_valid&&d.out_ready){
     first+=d.out_first;last+=d.out_last;
     if(!j){check(d.out_first);key=d.out_key;}
     check(!d.out_abort);
     fputc(d.out_data,stream);j++;
   }
   if(d.recon_valid){
     unsigned a=d.recon_addr-8192;
     check(a<7680&&!seen[a]);seen[a]=true;recon++;
     memcpy(fb+16*a,d.recon_data.data(),16);
   }
   phases[d.phase]++;
   bool done=d.done;
   check(!d.fault);
   if(done){
    check(i==7200&&j>0&&first==1&&last==1&&recon==7680&&d.frame_no==n+1);
    
    if(phases[14])fprintf(stderr,"extra42 %d %d\n",n,phases[14]);
    check(fwrite(fb,1,sizeof(fb),rec)==sizeof(fb));fflush(rec);fflush(stream);
    fprintf(f,"%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d\n",n,key,j,t+1,phases[1],phases[3],phases[4],phases[5],phases[6],d.balance,d.queued,d.room30,d.map_bits,d.passes,d.wide,d.far_count,d.bypassed);
    fflush(f);
   }
   d.clk=1;d.eval();
   if(done)break;
  }
 }
 d.final();fclose(rec);fclose(stream);fclose(f);
}
