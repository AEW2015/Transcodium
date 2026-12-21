/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef LPC7_SPLIT_FORMAT_H
#define LPC7_SPLIT_FORMAT_H

#define SPLIT_META 0x80000U
#define SPLIT_DATA 0x80080U
#define SPLIT_LIMIT 65536U
#define SPLIT_MAGIC 0x31543752U

#define PROGRESS_MAGIC 0x31504752U
#define PROGRESS_BYTES 512U
#define PROGRESS_STRIDE 640U
#define PROGRESS_MAX (SPLIT_LIMIT + (SPLIT_LIMIT - 1) / PROGRESS_BYTES * 128)

static inline u32 physical_span(u32 bytes)
{
    return ((bytes + 127) & ~127U) + ((bytes - 1) / PROGRESS_BYTES) * 128;
}

static inline u32 physical_data(u32 offset)
{
    return SPLIT_DATA + offset + (offset / PROGRESS_BYTES) * 128;
}

struct split_info {
	u32 size, q, padded;
};

static inline u32 split_word(const u8 *p)
{
	return (u32)p[0] | (u32)p[1] << 8 | (u32)p[2] << 16 | (u32)p[3] << 24;
}

static inline u64 split_id(const u8 *p)
{
	return (u64)split_word(p + 4) << 32 | split_word(p);
}

static inline bool split_descriptor(const u8 *base, u64 generation, u64 frame_id,
				    struct split_info *info)
{
	const u8 *desc = base + SPLIT_META;
	u32 packed = split_word(desc + 16);
	u32 i;

	info->size = packed & 0x1ffff;
	info->q = (packed >> 17) & 255;
	info->padded = (info->size + 127) & ~127U;
	if (split_id(desc) != generation || split_id(desc + 8) != frame_id ||
	    !info->size || info->size > SPLIT_LIMIT ||
	    (info->q != 120 && info->q != 160) || packed >> 25 ||
	    split_word(desc + 28) != SPLIT_MAGIC)
		return false;
	for (i = 20; i < 128; i += 4)
		if (i != 28 && split_word(desc + i))
			return false;
	for (i = info->size; i < info->padded; i++)
		if (base[physical_data(i)])
			return false;
	return true;
}

/* Prefix indices are zero-based, i=0 marks the first 512 bytes.
 * Each record occupies an entire later 128-byte transfer, with its own
 * generation, frame ID, length, Q and a distinct record type. */
static inline bool progress_valid(const u8 *p, u64 generation, u64 frame_id, u32 bytes, u32 q)
{
    u32 i;

    if (!bytes || bytes >= SPLIT_LIMIT || bytes % PROGRESS_BYTES ||
        (q != 120 && q != 160) || split_id(p) != generation ||
        split_id(p + 8) != frame_id || split_word(p + 16) != (bytes | (q << 17)) ||
        split_word(p + 28) != PROGRESS_MAGIC)
        return false;
    for (i = 20; i < 128; i += 4)
        if (i != 28 && split_word(p + i))
            return false;
    return true;
}

static inline bool progressive_matches(const u8 *base, const u8 *cached, u32 n,
                                       u32 size, u64 generation, u64 frame_id, u32 q)
{
    u32 i, take;

    if (size > SPLIT_LIMIT || !size || n > size || (n != size && n % PROGRESS_BYTES))
        return false;
    for (i = 0; i < size; i += PROGRESS_BYTES) {
        const u8 *p = base + physical_data(i);

        take = size - i < PROGRESS_BYTES ? size - i : PROGRESS_BYTES;
        if (i < n && memcmp(p, cached + i, take))
            return false;
        if (size - i > PROGRESS_BYTES &&
            !progress_valid(p + PROGRESS_BYTES, generation, frame_id, i + PROGRESS_BYTES, q))
            return false;
    }
    return true;
}

static inline bool split_upper(const u8 *base, u64 frame_id, const struct split_info *info)
{
	u32 bytes = split_word(base + SPLIT_META - 12);
	u32 sizes[3], counts[3] = {}, i, lane;
	const u8 *footer;

	if (bytes < 64 || bytes > SPLIT_META - 16 || (bytes - 64) % 136)
		return false;
	footer = base + bytes - 64;
	if (split_id(footer) != frame_id || split_word(footer + 16) != 250000000 ||
	    split_word(footer + 20) != 15 || split_word(footer + 36) != info->size ||
	    split_word(footer + 40) != 0x38525051 || split_word(footer + 44) != 64 ||
	    split_id(footer + 48) || split_word(footer + 56) != 0x37515642 ||
	    footer[63] != info->q)
		return false;
	for (lane = 0; lane < 3; lane++) {
		sizes[lane] = split_word(footer + 24 + 4*lane);
		if (!sizes[lane] || sizes[lane] > bytes)
			return false;
	}
	for (i = 0; i < bytes - 64; i += 136) {
		u64 tag = split_id(base + i);
		u32 offset, valid, j;

		if (tag < 1 || tag > 3)
			return false;
		lane = tag - 1;
		offset = counts[lane] * 128;
		if (offset >= sizes[lane])
			return false;
		counts[lane]++;
		valid = sizes[lane] - offset;
		for (j = valid; j < 128; j++)
			if (base[i + 8 + j])
				return false;
	}
	for (lane = 0; lane < 3; lane++)
		if (counts[lane] != (sizes[lane] + 127) / 128)
			return false;
	return true;
}
#endif
