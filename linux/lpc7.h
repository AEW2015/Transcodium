/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef LATTICE_LPC7_H
#define LATTICE_LPC7_H
#include <linux/ioctl.h>
#include <linux/types.h>

#define LPC7_BDF "0000:07:00.0"
#define LPC7_NAME "lpc7-" LPC7_BDF
#define LPC7_BYTES (1920U * 1088U * 3U / 2U)
#define LPC7_RESULT_BYTES 524288U
#define LPC7_WORDS (LPC7_BYTES / 4U)
#define LPC7_DONE 2U

struct lpc7_frame {
	/* Userspace pointers only. Neither is sent to the PCIe endpoint. */
	__aligned_u64 input;
	__aligned_u64 output;
	__aligned_u64 frame_id;
	__aligned_u64 dma_ns;
	__u32 status;
	__u32 link;
	__u32 h2c_words;
	__u32 c2h_words;
};

#define LPC7_FRAME _IOWR('L', 7, struct lpc7_frame)
#define LPC7_RESET _IO('L', 8)

/* Same synchronous request as LPC7_FRAME, plus a concurrent read-only
 * snapshot interface on this opener's file descriptor. No user DMA. */
#define LPC7_TAGGED _IOWR('L', 9, struct lpc7_frame)
#define PILOT_COMPLETE 1
#define PILOT_FENCED 2
#define PILOT_ABORT 4
struct lpc7_pilot {
	__aligned_u64 frame_id;
	__u32 offset;
	__u32 want;
	__aligned_u64 ready_ns;
	__u32 available;
	__u32 flags;
	__u32 q;
	__u32 bytes;
	__u8 payload[512];
};
#define LPC7_PILOT _IOWR('L', 10, struct lpc7_pilot)
/* Split preserves the three upper records in output and serves the committed
 * fourth tile via LPC7_PILOT. The bitstream must implement CONFIG[9].
 */
#define LPC7_SPLIT _IOWR('L', 11, struct lpc7_frame)
#endif
