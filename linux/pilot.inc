/* All writes originate on the original serialized transfer path. The
 * reader never accesses PCI registers, DMA memory, or user DMA addresses.
 * Bound storage to one tile. Never wait for the reader to consume data. */
static void pilot_begin(struct lpc7 *dev, u64 id, bool enable, bool split)
{
	struct pilot_cache *c = &dev->pilot;

	spin_lock(&c->lock);
	c->enabled = enable;
	c->split = split;
	c->id = id;
	c->cursor = c->size = c->flags = c->q = 0;
	spin_unlock(&c->lock);
}

static bool marker(u64 tag, u64 id)
{
	return tag >> 56 == 0xd6 && (u32)(tag >> 24) == lower_32_bits(id) &&
	       !(tag & GENMASK_ULL(23, 18)) && (u8)tag >= 1 && (u8)tag <= 4;
}

/* Called by the sole DMA producer. Packet k contains a 64-bit marker
 * followed by 128 data bytes. Marker k+2 is in a strictly later 128-byte
 * MWr TLP than the last byte of k, for all 16 alignments. The writer
 * has one requester/traffic class, RO=0, and writes consecutive blocks.
 * Use the later TLP as a release witness. The final 2 records require
 * the existing fence. Neither a k+1 marker nor a changed payload byte
 * is sufficient. Uncommitted bytes may be sent, never displayed. */
static void pilot_scan(struct lpc7 *dev, bool fenced, u32 limit)
{
	struct pilot_cache *c = &dev->pilot;
	u8 *base = (u8 *)dev->out.data;
	u32 pos, len, q;
	u64 tag;
	bool last;

	if (!c->enabled || c->flags)
		return;
	for (pos = c->cursor; pos + 136 <= limit; pos += 136) {
		if (!fenced) {
			if (pos + 280 > limit ||
			    !marker(le64_to_cpu(READ_ONCE(*(__le64 *)(base + pos + 272))), c->id))
				break;
			dma_rmb();
		}
		tag = le64_to_cpu(READ_ONCE(*(__le64 *)(base + pos)));
		if (!marker(tag, c->id) || ((u8)tag != 4 && (tag & BIT(15))))
			goto invalid;
		if ((u8)tag != 4)
			continue;
		last = tag & BIT(15);
		len = last ? (tag >> 8) & 127 : 128;
		if (!len)
			len = 128;
		q = (tag & BIT(17)) ? 160 : 120;
		if (!(tag & BIT(16)) || (c->q && c->q != q) ||
		    c->size + len > TAGGED_PILOT_LIMIT ||
		    memchr_inv(base + pos + 8 + len, 0, 128 - len))
			goto invalid;
		spin_lock(&c->lock);
		c->q = q;
		memcpy(c->data + c->size, base + pos + 8, len);
		c->time[c->size / 128] = ktime_get_ns();
		c->size += len;
		if (last)
			c->flags = PILOT_COMPLETE;
		spin_unlock(&c->lock);
		if (last)
			break;
	}
	c->cursor = pos;
	return;
invalid:
	spin_lock(&c->lock);
	c->flags = PILOT_ABORT;
	spin_unlock(&c->lock);
}

static u32 pilot_status(struct lpc7 *dev)
{
	u32 status = ioread32(dev->bar + STATUS);

	if (dev->pilot.split && status != U32_MAX)
		split_scan(dev);
	else if (status == BUSY)
		pilot_scan(dev, false, LPC7_RESULT_BYTES - 16);
	return status;
}

/* The synchronous frame retains the original fence, status, trailer,
 * identity and guard checks. Once fenced, reconcile the tagged result
 * against the independent pilot snapshot before allowing final commit. */
static bool pilot_verify(struct lpc7 *dev)
{
	struct pilot_cache *c = &dev->pilot;
	u8 *base = (u8 *)dev->out.data;
	u32 n = le32_to_cpu(*(__le32 *)(base + LPC7_RESULT_BYTES - 12));
	u32 pos, used = 0;
	u64 tag;

	if (n < 64 || n > LPC7_RESULT_BYTES - 16 || (n - 64) % 136)
		return false;
	n -= 64;
	if (le64_to_cpu(*(__le64 *)(base + n)) != c->id ||
	    le32_to_cpu(*(__le32 *)(base + n + 56)) != 0x37515642)
		return false;
	pilot_scan(dev, true, n);
	if (c->flags != PILOT_COMPLETE || !c->size ||
	    c->size != le32_to_cpu(*(__le32 *)(base + n + 36)) || c->q != base[n + 63])
		return false;
	for (pos = 0; pos < n; pos += 136) {
		u32 len;

		tag = le64_to_cpu(*(__le64 *)(base + pos));
		if (!marker(tag, c->id))
			return false;
		if ((u8)tag != 4) {
			if (tag & BIT(15))
				return false;
			continue;
		}
		if (used >= c->size)
			return false;
		len = min(128U, c->size - used);
		if (memcmp(c->data + used, base + pos + 8, len))
			return false;
		used += len;
		if (!!(tag & BIT(15)) != (used == c->size))
			return false;
	}
	return used == c->size;
}

static long pilot_read(struct lpc7 *dev, void __user *user)
{
	struct pilot_cache *c = &dev->pilot;
	struct lpc7_pilot r = {};
	long rc = 0;

	if (copy_from_user(&r, user, offsetof(struct lpc7_pilot, ready_ns)))
		return -EFAULT;
	if (!r.want || r.want > sizeof(r.payload) || r.offset >= SPLIT_LIMIT)
		return -EINVAL;
	spin_lock(&c->lock);
	if (r.offset >= (c->split ? SPLIT_LIMIT : TAGGED_PILOT_LIMIT)) {
		rc = -EINVAL;
	} else if (!c->enabled || c->id != r.frame_id) {
		rc = -EAGAIN;
	} else if (c->flags & PILOT_ABORT) {
		r.flags = PILOT_ABORT;
	} else if (r.offset > c->size) {
		rc = -EINVAL;
	} else {
		r.flags = c->flags;
		r.q = c->q;
		r.available = c->size;
		r.bytes = min(r.want, c->size - r.offset);
		if (r.bytes) {
			r.ready_ns = c->time[c->split ? 0 : (r.offset + r.bytes - 1) / 128];
			memcpy(r.payload, c->data + r.offset, r.bytes);
		}
	}
	spin_unlock(&c->lock);
	if (rc)
		return rc;
	return copy_to_user(user, &r, sizeof(r)) ? -EFAULT : 0;
}
