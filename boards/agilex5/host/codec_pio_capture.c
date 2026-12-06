#define _POSIX_C_SOURCE 200809L
#include "codec_pio.h"
#include <fcntl.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static uint32_t rd(void *base,unsigned offset){return *(volatile uint32_t*)((char*)base+offset);}
static void wr(void *base,unsigned offset,uint32_t v){*(volatile uint32_t*)((char*)base+offset)=v;}
static uint64_t clock_ns(clockid_t clock){
    struct timespec t;
    if(clock_gettime(clock,&t)) abort();
    return (uint64_t)t.tv_sec*1000000000ull+t.tv_nsec;
}
static uint64_t now(void *unused){(void)unused; return clock_ns(CLOCK_MONOTONIC);}

static int wait_for_release(uint64_t release_ns) {
    struct timespec release = {
        .tv_sec = (time_t)(release_ns / UINT64_C(1000000000)),
        .tv_nsec = (long)(release_ns % UINT64_C(1000000000))
    };
    int error;
    do {
        error = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &release, NULL);
    } while (error == EINTR);
    return error;
}

static int abort_ddr_picture(const struct codec_pio_io *io,const uint8_t *input,size_t length,bool inter) {
    const uint64_t timeout=UINT64_C(3000000000);
    void *ctx=io->context;
    uint32_t before, accepted, retired, commits, flags, reads_before, reads;
    int result=codec_pio_ddr_stat(io,1,&before,timeout);
    if(result || (result=codec_pio_ddr_stat(io,4,&commits,timeout)) ||
       (result=codec_pio_ddr_stat(io,3,&reads_before,timeout))) return result;
    const uint64_t start=io->now_ns(ctx);
    io->write(ctx,PIO_SESSION,UINT32_C(0x61626f72));
    io->write(ctx,PIO_SEQ,inter);
    for(size_t i=0;i<length;i++) {
        uint32_t state;
        do {
            if(io->now_ns(ctx)-start>=timeout) return -ETIMEDOUT;
            state=io->read(ctx,PIO_STATE);
            if(!(state&4) || (state&(2|32|64))) return -EIO;
        } while(!(state&1));
        io->write(ctx,PIO_INPUT,input[i] | (i+1==length ? 256u : 0u));
    }
    do {
        if(io->now_ns(ctx)-start>=timeout) return -ETIMEDOUT;
        if(io->read(ctx,PIO_STATE)&2) return -EPROTO;
        if((result=codec_pio_ddr_stat(io,1,&accepted,timeout)) ||
           (result=codec_pio_ddr_stat(io,3,&reads,timeout))) return result;
    } while(accepted-before<32 || (inter && reads==reads_before));
    io->write(ctx,PIO_DDR_RESET,UINT32_C(0x53455353));
    do {
        if(io->now_ns(ctx)-start>=timeout) return -ETIMEDOUT;
        flags=io->read(ctx,PIO_STATE);
    } while(!(flags&4) || (flags&0x7a) || io->read(ctx,PIO_IN_COUNT));
    do {
        if(io->now_ns(ctx)-start>=timeout) return -ETIMEDOUT;
        if((result=codec_pio_ddr_stat(io,0,&flags,timeout))) return result;
    } while((flags&0x1f)!=0x0c);
    uint32_t after_commits;
    if((result=codec_pio_ddr_stat(io,1,&accepted,timeout)) ||
       (result=codec_pio_ddr_stat(io,2,&retired,timeout)) ||
       (result=codec_pio_ddr_stat(io,4,&after_commits,timeout))) return result;
    if(after_commits!=commits || accepted!=retired || accepted==before) return -EPROTO;
    fprintf(stderr,"DDR_RESET_PASS picture=%c accepted_before=%" PRIu32 " accepted_after=%" PRIu32
                   " retired_after=%" PRIu32 " commits=%" PRIu32 " reference_beats_before_reset=%" PRIu32 "\n",
            inter ? 'P' : 'I',before,accepted,retired,commits,reads-reads_before);
    return 0;
}

static int prime_and_abort_p_picture(const struct codec_pio_io *io, FILE *input, FILE *lengths) {
    uint8_t *source=NULL;
    uint8_t output[65536];
    struct codec_pio_result completion;
    size_t length;
    int error=-EINVAL;
    for(unsigned frame=0;frame<2;frame++) {
        if(fscanf(lengths,"%zu",&length)!=1 || !length || length>(1u<<24)) {error=-EINVAL;goto done;}
        uint8_t *next=realloc(source,length);
        if(!next) {error=-ENOMEM;goto done;}
        source=next;
        if(fread(source,1,length,input)!=length) {error=-EIO;goto done;}
        if(frame==0) {
            error=codec_pio_submit(io,UINT32_C(0x61626f72),0,0,source,length,output,sizeof(output),
                                   UINT64_C(1000000000),&completion);
            if(error || completion.status) {if(!error) error=-EPROTO;goto done;}
        } else error=abort_ddr_picture(io,source,length,true);
    }
done:
    free(source);
    rewind(input);
    rewind(lengths);
    return error;
}

int main(int argc,char **argv) {
    const char *program = argv[0];
    int paced = 0, profiled = 0, diagnostics = 0, reset_trial = 0;
    struct codec_pio_idle_poll idle_poll={0, wait_for_release};
    const char poll_flag[]="--idle-poll-us=";
    while (argc > 1) {
        if (!paced && strcmp(argv[1], "--pace-30") == 0) paced = 1;
        else if (!profiled && strcmp(argv[1], "--profile") == 0) profiled = 1;
        else if (!diagnostics && strcmp(argv[1], "--ddr-diagnostics") == 0) diagnostics = 1;
        else if (!reset_trial && strcmp(argv[1], "--ddr-abort-first-au") == 0) reset_trial = 1;
        else if (!reset_trial && strcmp(argv[1], "--ddr-abort-first-p") == 0) reset_trial = 2;
        else if (!idle_poll.interval_ns && strncmp(argv[1],poll_flag,sizeof(poll_flag)-1)==0) {
            const char *value=argv[1]+sizeof(poll_flag)-1;
            char *end;
            errno=0;
            const unsigned long interval=strtoul(value,&end,10);
            if(*value<'0' || *value>'9' || errno || *end || interval<1 || interval>10000) {
                fprintf(stderr,"idle polling interval must be 1 to 10000 microseconds\n");
                return 2;
            }
            idle_poll.interval_ns=interval*UINT64_C(1000);
        }
        else break;
        argc--;
        argv++;
    }
    if(argc != 6 || argv[1][0]=='-') {
        fprintf(stderr,"usage: %s [--pace-30] [--profile] [--idle-poll-us=N] [--ddr-diagnostics] [--ddr-abort-first-au|--ddr-abort-first-p] /sys/bus/pci/devices/BDF/resource0 elementary.hevc au_lengths.txt capture.obu completions.csv\n",program);
        return 2;
    }
    const uint16_t le=1;
    if(*(const uint8_t*)&le!=1) {fprintf(stderr,"little-endian host required\n"); return 1;}
    int fd=open(argv[1],O_RDWR|O_SYNC);
    if(fd<0){perror("BAR0"); return 1;}
    void *map=mmap(NULL,4096,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);
    if(map==MAP_FAILED){perror("mmap BAR0"); return 1;}
    struct codec_pio_io io={map,rd,wr,now};
    uint32_t abi;
    int error=codec_pio_probe(&io,&abi);
    if(error){fprintf(stderr,"codec BAR identity/ABI: %s\n",strerror(-error)); return 1;}
    if((diagnostics || reset_trial) && !(abi&PIO_ABI_DDR_STATS)) {
        fprintf(stderr,"DDR diagnostics are unavailable on this image\n");
        return 1;
    }
    FILE *input=fopen(argv[2],"rb"), *lengths=fopen(argv[3],"r");
    if(!input || !lengths){perror("open packet input"); return 1;}
    if(reset_trial==2 && (error=prime_and_abort_p_picture(&io,input,lengths))) {
        fprintf(stderr,"mid-P-picture DDR session reset: %s\n",strerror(-error));return 1;
    }
    // Exclusive creation keeps an earlier capture intact.
    FILE *out=fopen(argv[4],"wbx"), *log=fopen(argv[5],"wx");
    if(!out || !log){perror("open new capture/log"); return 1;}
    fprintf(log,"sequence,pts,input_bytes,output_bytes,status,submit_ns,complete_ns%s%s%s\n",
            paced ? ",scheduled_ns" : "", profiled ?
            ",last_input_write_ns,first_av1_byte_ns,terminal_event_ns,state_reads" : "",
            diagnostics ? ",ddr_flags,ddr_aw_w,ddr_b,ddr_r,ddr_commits,decoded_crc32,reference_crc32,reference_wait_cycles,write_wait_cycles" : "");
    uint8_t *source=NULL; size_t allocated=0; uint8_t dest[65536];
    size_t length=0; uint32_t seq=0; uint32_t session=(uint32_t)now(NULL);
    const uint64_t host_start_ns=profiled ? now(NULL) : 0;
    const uint64_t cpu_start_ns=profiled ? clock_ns(CLOCK_PROCESS_CPUTIME_ID) : 0;
    uint64_t epoch_ns = 0;
    int field;
    while((field=fscanf(lengths,"%zu",&length))==1) {
        if(!length || length>(1u<<24)) {fprintf(stderr,"invalid diagnostic AU length\n");return 1;}
        if(length>allocated){void *next=realloc(source,length); if(!next){perror("AU buffer");return 1;} source=next; allocated=length;}
        if(fread(source,1,length,input)!=length){fprintf(stderr,"incomplete AU\n");return 1;}
        if(seq==0 && reset_trial==1 && (error=abort_ddr_picture(&io,source,length,false))) {
            fprintf(stderr,"mid-picture DDR session reset: %s\n",strerror(-error));
            return 1;
        }
        struct codec_pio_result result={0};
        uint64_t scheduled_ns = 0;
        if (paced) {
            if (seq == 0) epoch_ns = now(NULL);
            scheduled_ns = epoch_ns + (uint64_t)seq * UINT64_C(1000000000) / 30;
            if (seq != 0 && (error = wait_for_release(scheduled_ns)) != 0) {
                fprintf(stderr,"sequence %u: clock_nanosleep: %s\n",seq,strerror(error));
                return 1;
            }
        }
        struct codec_pio_profile profile;
        uint64_t begin=now(NULL);
        error=codec_pio_submit_profiled(&io,session,seq,seq,source,length,dest,sizeof(dest),
                                        UINT64_C(30000000000),&result,profiled ? &profile : NULL,
                                        idle_poll.interval_ns ? &idle_poll : NULL);
        uint64_t end=now(NULL);
        if(error) {fprintf(stderr,"sequence %u: %s\n",seq,strerror(-error));return 1;}
        fprintf(log,"%u,%u,%zu,%zu,%u,%" PRIu64 ",%" PRIu64,seq,seq,length,result.output_bytes,result.status,begin,end);
        if (paced) fprintf(log,",%" PRIu64,scheduled_ns);
        if (profiled) fprintf(log,",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64,
                              profile.last_input_write_ns,profile.first_av1_byte_ns,
                              profile.terminal_event_ns,profile.state_reads);
        if(diagnostics) {
            for(unsigned index=0;index<9;index++) {
                uint32_t value;
                error=codec_pio_ddr_stat(&io,index,&value,UINT64_C(1000000000));
                if(error){fprintf(stderr,"DDR statistic %u: %s\n",index,strerror(-error));return 1;}
                fprintf(log,",%" PRIu32,value);
            }
        }
        fputc('\n',log);
        if(fflush(log))return 1;
        if(result.status){fprintf(stderr,"codec rejected sequence %u: %u\n",seq,result.status);return 1;}
        if(fwrite(dest,1,result.output_bytes,out)!=result.output_bytes)return 1;
        seq++;
    }
    if(field!=EOF || !seq || fgetc(input)!=EOF || ferror(input) || ferror(lengths)){
        fprintf(stderr,"AU length manifest does not account for entire input\n");return 1;
    }
    free(source);
    if(fclose(out) || fclose(log))return 1;
    if(profiled) {
        const uint64_t elapsed_cpu_ns=clock_ns(CLOCK_PROCESS_CPUTIME_ID)-cpu_start_ns;
        const uint64_t elapsed_wall_ns=now(NULL)-host_start_ns;
        fprintf(stderr,"CAPTURE_PROFILE frames=%u wall_ns=%" PRIu64 " cpu_ns=%" PRIu64 "\n",
                seq,elapsed_wall_ns,elapsed_cpu_ns);
    }
    fclose(input); fclose(lengths); munmap(map,4096); close(fd);
    return 0;
}
