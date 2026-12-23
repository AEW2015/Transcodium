/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef LATTICE_LPC7_H
#define LATTICE_LPC7_H
#include <linux/ioctl.h>
#include <linux/types.h>

#define LPC7_BDF "0000:07:00.0"
#define LPC7_NAME "lpc7-" LPC7_BDF
#define LPC7_BYTES 1150976U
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
#endif
