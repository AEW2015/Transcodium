#ifndef CODEC_PIO_H
#define CODEC_PIO_H
#include <errno.h>
#include <stddef.h>
#include <stdint.h>

enum { PIO_ID=0x00, PIO_STATE=0x04, PIO_INPUT=0x08, PIO_EVENT=0x0c,
       PIO_IN_COUNT=0x10, PIO_OUT_COUNT=0x14, PIO_DONE_COUNT=0x18, PIO_ABI=0x1c,
       PIO_SEQ=0x20, PIO_PTS_LO=0x24, PIO_PTS_HI=0x28, PIO_SESSION=0x2c, PIO_INPUT_WORD=0x30,
       PIO_DDR_STATS=0x34, PIO_DDR_VALUE=0x38, PIO_DDR_RESET=0x3c, PIO_OUTPUT_WORD=0x40 };
#define PIO_ABI_INPUT_WORD UINT32_C(0x00000400)
#define PIO_ABI_DDR_STATS UINT32_C(0x00001000)
#define PIO_ABI_OUTPUT_WORD UINT32_C(0x00004000)
/* With PIO_ABI_OUTPUT_WORD, STATE describes the next held event. Reading
 * OUTPUT_WORD consumes the indicated 1-4 little-endian bytes atomically.
 * EVENT remains the byte-at-a-time pop and still carries the terminal. */
#define PIO_STATE_OUTPUT_COUNT_SHIFT 8
#define PIO_STATE_OUTPUT_COUNT_MASK UINT32_C(0x00000700)
#define PIO_STATE_OUTPUT_LAST UINT32_C(0x00000800)
#define PIO_STATE_OUTPUT_TERMINAL UINT32_C(0x00001000)
struct codec_pio_io {
    void *context;
    uint32_t (*read)(void *, unsigned);
    void (*write)(void *, unsigned, uint32_t);
    uint64_t (*now_ns)(void *);
};
struct codec_pio_result { size_t output_bytes; uint8_t status; };
struct codec_pio_profile {
    uint64_t last_input_write_ns, first_av1_byte_ns, terminal_event_ns;
    uint64_t state_reads;
};
struct codec_pio_idle_poll {
    uint64_t interval_ns;
    int (*wait_until)(uint64_t);
};
static inline int codec_pio_probe(const struct codec_pio_io *io,uint32_t *abi) {
    if(io->read(io->context,PIO_ID)!=UINT32_C(0x35435648)) return -ENODEV;
    *abi=io->read(io->context,PIO_ABI);
    return (*abi>>24)==1 && (*abi&255)==1 ? 0 : -EPROTONOSUPPORT;
}
static inline int codec_pio_ddr_stat(const struct codec_pio_io *io, unsigned index,
                                    uint32_t *value, uint64_t timeout_ns) {
    void *ctx=io->context;
    const uint64_t start=io->now_ns(ctx);
    uint32_t state;
    do {
        if(io->now_ns(ctx)-start>=timeout_ns) return -ETIMEDOUT;
        state=io->read(ctx,PIO_DDR_STATS);
        if(state&2) return -EPROTO;
    } while(!(state&1));
    io->write(ctx,PIO_DDR_STATS,index);
    while(!(io->read(ctx,PIO_DDR_STATS)&2))
        if(io->now_ns(ctx)-start>=timeout_ns) return -ETIMEDOUT;
    *value=io->read(ctx,PIO_DDR_VALUE);
    return 0;
}
static inline int codec_pio_submit_profiled(const struct codec_pio_io *io,uint32_t session,uint32_t seq,uint64_t pts,
                                            const uint8_t *src,size_t length,uint8_t *dst,size_t capacity,
                                            uint64_t timeout_ns,struct codec_pio_result *result,
                                            struct codec_pio_profile *profile,
                                            const struct codec_pio_idle_poll *idle_poll) {
    if(!src || !length || length>UINT32_MAX || (!dst && capacity) || !result) return -EINVAL;
    if(profile) *profile=(struct codec_pio_profile){0,0,0,1};
    void *ctx=io->context;
    uint32_t state=io->read(ctx,PIO_STATE);
    if(!(state&4) || (state&(8|2|32|64))) return -EBUSY;
    const uint32_t abi=io->read(ctx,PIO_ABI);
    const int word_ingress=(abi&PIO_ABI_INPUT_WORD)!=0;
    const int word_egress=(abi&PIO_ABI_OUTPUT_WORD)!=0;
    const uint32_t in_before=io->read(ctx,PIO_IN_COUNT),out_before=io->read(ctx,PIO_OUT_COUNT);
    const uint32_t done_before=io->read(ctx,PIO_DONE_COUNT);
    io->write(ctx,PIO_SEQ,seq); io->write(ctx,PIO_PTS_LO,(uint32_t)pts);
    io->write(ctx,PIO_PTS_HI,(uint32_t)(pts>>32)); io->write(ctx,PIO_SESSION,session);
    size_t sent=0, received=0;
    unsigned endings=0;
    uint64_t start=io->now_ns(ctx);
    for (;;) {
        const uint64_t before_poll=io->now_ns(ctx);
        if(before_poll-start>=timeout_ns) return -ETIMEDOUT;
        state=io->read(ctx,PIO_STATE);
        if(profile) profile->state_reads++;
        if((state&(32|64)) || !(state&4)) return -EIO;
        if(state&2) {
            unsigned count=1;
            uint32_t data;
            int last;
            if(word_egress && !(state&PIO_STATE_OUTPUT_TERMINAL)) {
                count=(state&PIO_STATE_OUTPUT_COUNT_MASK)>>PIO_STATE_OUTPUT_COUNT_SHIFT;
                if(count<1 || count>4 || endings) return -EPROTO;
                data=io->read(ctx,PIO_OUTPUT_WORD);
                last=(state&PIO_STATE_OUTPUT_LAST)!=0;
            } else {
                const uint32_t ev=io->read(ctx,PIO_EVENT);
                if(!(ev>>31)) return -EPROTO;
                if(ev&512) {
                    if(profile) profile->terminal_event_ns=io->now_ns(ctx);
                    result->status=(uint8_t)ev; result->output_bytes=received;
                    if(sent!=length || (result->status ? received!=0 : (!received || endings!=1))) return -EPROTO;
                    if(io->read(ctx,PIO_SEQ)!=seq || io->read(ctx,PIO_SESSION)!=session ||
                       io->read(ctx,PIO_PTS_LO)!=(uint32_t)pts || io->read(ctx,PIO_PTS_HI)!=(uint32_t)(pts>>32) ||
                       io->read(ctx,PIO_IN_COUNT)-in_before!=sent || io->read(ctx,PIO_OUT_COUNT)-out_before!=received ||
                       io->read(ctx,PIO_DONE_COUNT)-done_before!=1) return -EPROTO;
                    return received>capacity ? -ENOSPC : 0;
                }
                if(word_egress) return -EPROTO;
                data=ev;
                last=(ev&256)!=0;
            }
            if(endings) return -EPROTO;
            if(profile && !received) profile->first_av1_byte_ns=io->now_ns(ctx);
            for(unsigned lane=0;lane<count;lane++) {
                if(received<capacity) dst[received]=(uint8_t)(data>>(8*lane));
                received++;
            }
            if(last) endings++;
        }
        if(sent<length && (state&1)) {
            if(word_ingress && length-sent>4) {
                const uint32_t word=(uint32_t)src[sent] | ((uint32_t)src[sent+1]<<8) |
                                    ((uint32_t)src[sent+2]<<16) | ((uint32_t)src[sent+3]<<24);
                io->write(ctx,PIO_INPUT_WORD,word);
                sent+=4;
            } else {
                uint32_t byte=src[sent++];
                if(sent==length) byte|=256;
                io->write(ctx,PIO_INPUT,byte);
            }
            if(profile && sent==length) profile->last_input_write_ns=io->now_ns(ctx);
        }
        // Idle waiting is confined to the interval after ingress and before
        // the first output. Read every available output event without a delay.
        if(idle_poll && sent==length && !received && !(state&2)) {
            const uint64_t remaining=timeout_ns-(before_poll-start);
            const uint64_t delay=remaining<idle_poll->interval_ns ? remaining : idle_poll->interval_ns;
            const int error=idle_poll->wait_until(before_poll+delay);
            if(error) return -error;
        }
    }
}
static inline int codec_pio_submit(const struct codec_pio_io *io,uint32_t session,uint32_t seq,uint64_t pts,
                                   const uint8_t *src,size_t length,uint8_t *dst,size_t capacity,
                                   uint64_t timeout_ns,struct codec_pio_result *result) {
    return codec_pio_submit_profiled(io,session,seq,pts,src,length,dst,capacity,timeout_ns,result,NULL,NULL);
}
#endif
