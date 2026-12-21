// SPDX-License-Identifier: GPL-2.0-only
// Run the actual scanner against RTL writes, then challenge framing and commit.
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
typedef uint32_t __le32;
#define min(a,b) ((a)<(b)?(a):(b))
#define READ_ONCE(x) (x)
#define le32_to_cpu(x) (x)
#define SPLIT_STATE 0
#define SPLIT_GEN_LO 1
#define SPLIT_GEN_HI 2
#define SPLIT_COMMITTED 1
#define PILOT_COMPLETE 1
#define PILOT_FENCED 2
#define PILOT_ABORT 4
#define spin_lock(lock) assert(!(*(lock))++)
#define spin_unlock(lock) assert((*(lock))--==1)
#include "split_format.h"
typedef int spinlock_t;
#include "pilot_cache.h"
struct lpc7 {
    struct pilot_cache pilot;
    struct { void *data; } out;
    u32 bar[3];
};
static unsigned barriers;
static u32 ioread32(const u32 *p) {return *p;}
static u64 ktime_get_ns(void) {return 7654+barriers;}
static void dma_rmb(void) {barriers++;}
#define LPC7_RESULT_BYTES SPLIT_META
#include "split.inc"
static _Alignas(8) u8 captured[SPLIT_DATA+PROGRESS_MAX+128],physical[PROGRESS_MAX],raw[SPLIT_LIMIT];
static struct lpc7 dev;
static void put(u8 *p, u32 value)
{
    for(int i=0;i<4;i++)p[i]=value>>(8*i);
}
static void snapshot(u8 *p, u64 id, u64 gen, u32 size, u32 q, u32 magic)
{
    memset(p,0,128);
    put(p,gen);put(p+4,gen>>32);
    put(p+8,id);put(p+12,id>>32);
    put(p+16,size|(q<<17));put(p+28,magic);
}
static void reset(u64 gen,u64 id)
{
    memset(&dev,0,sizeof dev);
    memset(captured+SPLIT_META,0xa5,sizeof captured-SPLIT_META);
    dev.out.data=captured;
    dev.pilot.split=true;
    dev.pilot.id=id;dev.pilot.generation=gen;
    dev.bar[SPLIT_GEN_LO]=gen;dev.bar[SPLIT_GEN_HI]=gen>>32;
    barriers=0;
}
static void success(u64 id,u64 gen,u32 size,u32 q,bool compare_upper)
{
    u8 *dst=captured+SPLIT_DATA,*desc=captured+SPLIT_META;
    u32 last_prefix=0;
    reset(gen,id);
    for (u32 i=0;i<physical_span(size);i+=128) {
        /* All payload slots of this group precede the marker. Present its
         * last line and magic before the rest to exercise partial visibility. */
        memcpy(dst+i+64,physical+i+64,64);
        memcpy(dst+i+28,physical+i+28,4);
        split_scan(&dev);
        assert(!dev.pilot.flags && dev.pilot.size==last_prefix);
        memcpy(dst+i,physical+i,64);
        split_scan(&dev);
        if(i%640==512)last_prefix+=512;
        assert(!dev.pilot.flags && dev.pilot.size==last_prefix);
        assert(!last_prefix || (dev.pilot.q==q && !memcmp(raw,dev.pilot.data,last_prefix)));
    }
    assert(last_prefix==((size-1)/512)*512);
    snapshot(desc,id,gen,size,q,SPLIT_MAGIC);
    split_scan(&dev);
    assert(!dev.pilot.flags);
    dev.bar[SPLIT_STATE]=2;split_scan(&dev);assert(!dev.pilot.flags);
    dev.bar[SPLIT_STATE]=1;dev.bar[SPLIT_GEN_HI]^=1;
    split_scan(&dev);assert(!dev.pilot.flags);
    dev.bar[SPLIT_GEN_HI]^=1;split_scan(&dev);
    assert(dev.pilot.flags==3 && dev.pilot.size==size && dev.pilot.q==q);
    assert(!memcmp(raw,dev.pilot.data,size));
    assert(expected_output_words(&dev)*4==SPLIT_DATA+physical_span(size));
    assert(!dev.pilot.lock);
    if(compare_upper) {
        assert(split_verify(&dev));
        captured[0]=4;assert(!split_verify(&dev));
        dev.bar[SPLIT_STATE]=4;split_scan(&dev);
        assert(dev.pilot.flags==3);
    }
}
static void bad(u64 id,u64 gen,u32 size,u32 q)
{
    u8 *dst=captured+SPLIT_DATA,*desc=captured+SPLIT_META;
    for(int k=0;k<13;k++) {
        reset(gen,id);
        memcpy(dst,physical,physical_span(size));
        snapshot(desc,id,gen,size,q,SPLIT_MAGIC);
        if(k==0)desc[0]^=1;
        if(k==1)desc[12]^=1;
        if(k==2)desc[28]^=1;
        if(k==3)put(desc+16,(SPLIT_LIMIT+1)|(q<<17));
        if(k==4)desc[127]^=1;
        if(k==5)dst[512+16]^=1;
        if(k==6)dst[512+8]^=1;
        if(k==7)dst[512+28]^=1;
        if(k==8)dst[512+127]^=1;
        if(k==9)dst[512+4]^=1;
        if(k==10)put(dst+512+16,512|((q==120?160:120)<<17));
        if(k==11)dst[physical_data(size)-SPLIT_DATA]^=1;
        split_scan(&dev);
        assert(!dev.pilot.flags);
        if(k==12){assert(dev.pilot.size>0);dst[0]^=1;}
        dev.bar[SPLIT_STATE]=1;
        split_scan(&dev);
        assert(dev.pilot.flags==PILOT_ABORT);
    }
}
static void synthetic(u32 size,u32 q)
{
    u64 id=UINT64_MAX,gen=0x193456789ULL;
    memset(physical,0,sizeof physical);
    for(u32 i=0;i<size;i++) {
        raw[i]=(u8)((i*23)^size);
        physical[physical_data(i)-SPLIT_DATA]=raw[i];
        if(i && i%512==0)
            snapshot(physical+physical_data(i)-SPLIT_DATA-128,id,gen,i,q,PROGRESS_MAGIC);
    }
    success(id,gen,size,q,false);
    if(size>512 && size%128)bad(id,gen,size,q);
}
int main(int argc,char **argv)
{
    unsigned n=0;
    u32 sizes[]={1,7,8,9,127,128,129,511,512,513,514,639,640,641,1023,1024,1025,8191,8192,65535,65536};
    for(unsigned i=0;i<sizeof sizes/sizeof *sizes;i++) {
        synthetic(sizes[i],120);synthetic(sizes[i],160);
    }
    if (argc == 1) {
        puts("PASS split transport, 42 size/Q cases and corruption checks");
        return 0;
    }
    assert(argc==4);
    FILE *upper=fopen(argv[1],"rb"), *pilot=fopen(argv[2],"rb"), *writes=fopen(argv[3],"rb");
    assert(upper && pilot && writes);
    while(fread(captured,1,SPLIT_META,upper)==SPLIT_META){
        u32 size,q;
        assert(fread(&size,4,1,pilot)==1 && fread(&q,4,1,pilot)==1);
        assert(size>0 && size<=SPLIT_LIMIT && (q==120 || q==160));
        assert(fread(raw,1,size,pilot)==size);
        assert(fread(physical,1,physical_span(size),writes)==physical_span(size));
        u32 end=split_word(captured+SPLIT_META-12);
        assert(end>=64 && end<=SPLIT_META-16);
        success(split_id(captured+end-64),++n,size,q,true);
    }
    assert(n && feof(upper) && fgetc(pilot)==EOF && fgetc(writes)==EOF);
    printf("PASS %u progressive RTL frames, 42 size/Q boundaries, corrupt prefix and suffix, ID, fence and cache tests\n",n);
    fclose(upper);fclose(pilot);fclose(writes);return 0;
}
