/* SPDX-License-Identifier: GPL-2.0-only */
/* Compare this driver's UAPI to the x86-64 userspace frame struct. */
#include <stddef.h>
#include <stdio.h>
#include "lpc7.h"
#define MEMBER(name, offset) _Static_assert(offsetof(struct lpc7_frame,name) == offset, #name)
MEMBER(input,0);
MEMBER(output,8);
MEMBER(frame_id,16);
MEMBER(dma_ns,24);
MEMBER(status,32);
MEMBER(link,36);
MEMBER(h2c_words,40);
MEMBER(c2h_words,44);
int main(void) {
    printf("{\"ioctl\":%lu,\"reset\":%lu,\"size\":%zu,\"input\":%u,\"output\":%u}\n",
           (unsigned long)LPC7_FRAME, (unsigned long)LPC7_RESET,
           sizeof(struct lpc7_frame), LPC7_BYTES, LPC7_RESULT_BYTES);
    return 0;
}
