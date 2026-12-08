/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HAWKEYE_PCM_ASSET_H
#define HAWKEYE_PCM_ASSET_H

#include "hawkeye_paced_two_slot.h"
#ifdef __KERNEL__
#include <linux/errno.h>
#include <linux/string.h>
#else
#include <errno.h>
#include <stddef.h>
#include <string.h>
#endif

#define HK_PCM_MAGIC "HWPFX024"
#define HK_PCM_HEADER_BYTES (8U + 10U * HK_GROUP)

static inline hk_u32 hk_pcm_le32(const hk_u8 *source)
{
	return (hk_u32)source[0] | (hk_u32)source[1] << 8 |
	       (hk_u32)source[2] << 16 | (hk_u32)source[3] << 24;
}

/* The caller checks the fixed profile's aggregate size and digest. */
static inline int hk_pcm_load_asset(const hk_u8 *data, size_t size,
				    struct hk_fixture frames[HK_GROUP])
{
	size_t offset = HK_PCM_HEADER_BYTES;
	unsigned int index;

	if (size < offset || memcmp(data, HK_PCM_MAGIC, 8))
		return -EINVAL;
	for (index = 0; index < HK_GROUP; index++) {
		hk_u32 in = hk_pcm_le32(data + 8 + 4 * index);
		hk_u32 out = hk_pcm_le32(data + 8 + 4 * (HK_GROUP + index));
		hk_u8 access = data[8 + 8 * HK_GROUP + index];
		hk_u8 key = data[8 + 9 * HK_GROUP + index];

		if (access != (index % 3 == 0) || key != 1 ||
		    !in || in > HK_CODEC_MAX_INPUT || !out || out > HK_MAX_OUTPUT ||
		    (size_t)in + out > size - offset)
			return -EINVAL;
		frames[index] = (struct hk_fixture) {
			.input = data + offset, .oracle = data + offset + in,
			.input_bytes = in, .output_bytes = out,
			.input_random_access = access, .keyframe = key,
		};
		offset += (size_t)in + out;
	}
	return offset == size ? 0 : -EINVAL;
}

#endif
