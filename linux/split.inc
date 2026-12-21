static u64 split_generation(struct lpc7 *dev)
{
	u64 lo = ioread32(dev->bar + SPLIT_GEN_LO);
	u64 hi = ioread32(dev->bar + SPLIT_GEN_HI);

	return hi << 32 | lo;
}

/* The CPU initializes the entire coherent receive area to 0xa5 before
 * each generation. No slot is reused until the previous transfer has
 * drained. A record that matches the current frame is a later Memory
 * Write than the four data writes it describes. TX has RO=0, one TC and
 * one requester. After dma_rmb() only the earlier payload is consumed.
 * An in-progress record is retried. An invalid record after the fence
 * fails the request. A prefix never sets COMPLETE or FENCED. */
static void split_progress(struct lpc7 *dev)
{
    struct pilot_cache *c = &dev->pilot;
    const u8 *base = (const u8 *)dev->out.data;
    u32 pos = c->size;

    while (pos < SPLIT_LIMIT - PROGRESS_BYTES) {
        const u8 *src = base + physical_data(pos);
        const u8 *p = src + PROGRESS_BYTES;
        u32 q;

        if (le32_to_cpu(READ_ONCE(*(__le32 *)(p + 28))) != PROGRESS_MAGIC)
            break;
        dma_rmb();
        q = (split_word(p + 16) >> 17) & 255;
        if ((c->q && c->q != q) ||
            !progress_valid(p, c->generation, c->id, pos + PROGRESS_BYTES, q))
            break;
        /* The marker itself can arrive in pieces. All checks above
         * must succeed before publishing. The fence rechecks them. */
        dma_rmb();
        memcpy(c->data + pos, src, PROGRESS_BYTES);
        pos += PROGRESS_BYTES;
        spin_lock(&c->lock);
        c->time[0] = ktime_get_ns();
        c->q = q;
        c->size = pos;
        spin_unlock(&c->lock);
    }
}

static void split_scan(struct lpc7 *dev)
{
    struct pilot_cache *c = &dev->pilot;
    const u8 *base = (const u8 *)dev->out.data;
    struct split_info info;
    u32 state, pos, n;

    if (c->flags)
        return;
    state = ioread32(dev->bar + SPLIT_STATE);
    if (state == 0) {
        split_progress(dev);
        return;
    }
    if (state != SPLIT_COMMITTED || split_generation(dev) != c->generation)
        return;
    dma_rmb();
    if (!split_descriptor(base, c->generation, c->id, &info) ||
        (c->q && c->q != info.q) || c->size >= info.size ||
        !progressive_matches(base, c->data, c->size, info.size, c->generation, c->id, info.q)) {
        spin_lock(&c->lock);
        c->flags = PILOT_ABORT;
        spin_unlock(&c->lock);
        return;
    }

    for (pos = c->size; pos < info.size; pos += n) {
        n = min(info.size - pos, PROGRESS_BYTES);
        memcpy(c->data + pos, base + physical_data(pos), n);
    }
    spin_lock(&c->lock);
    c->time[0] = ktime_get_ns();
    c->q = info.q;
    c->size = info.size;
    c->flags = PILOT_COMPLETE | PILOT_FENCED;
    spin_unlock(&c->lock);
}

static u32 expected_output_words(struct lpc7 *dev)
{
	struct pilot_cache *c = &dev->pilot;

	if (!c->split)
		return LPC7_RESULT_BYTES / 4;
	return (SPLIT_DATA + (c->size ? physical_span(c->size) : 0)) / 4;
}

static bool split_verify(struct lpc7 *dev)
{
	struct pilot_cache *c = &dev->pilot;
	const u8 *base = (const u8 *)dev->out.data;
	struct split_info info;

	return c->flags == (PILOT_COMPLETE | PILOT_FENCED) &&
		split_generation(dev) == c->generation &&
		split_descriptor(base, c->generation, c->id, &info) &&
		info.size == c->size && info.q == c->q &&
		progressive_matches(base, c->data, c->size, info.size, c->generation, c->id, info.q) &&
		split_upper(base, c->id, &info);
}
