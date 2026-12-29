/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef LATTICE_CPAV2_H
#define LATTICE_CPAV2_H
#include <linux/ioctl.h>
#include <linux/types.h>

#define CPAV2_BDF "0000:07:00.0"
#define CPAV2_NAME "cpav2-" CPAV2_BDF
#define CPAV2_BYTES 1150976U
#define CPAV2_RESULT_BYTES 524288U
#define CPAV2_WORDS (CPAV2_BYTES / 4U)
#define CPAV2_DONE 2U

struct cpav2_frame {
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

#define CPAV2_FRAME _IOWR('V', 71, struct cpav2_frame)
#define CPAV2_RESET _IO('V', 72)
#endif
