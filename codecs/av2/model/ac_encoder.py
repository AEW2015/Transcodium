"""Offline oracle for the AC profile. The active camera uses RTL only."""
from collections import deque

import numpy as np

import ac_inverse
from ac_forward import blocks
import av2_range
from encoder import FRAME, positions, packet

N = 36
SPILL = 32768
RECENT_TILES = 29
KEY_PRESSURE_BYTES = 614400
REDUCED_KEY_LIMIT = 12
INTER_PRESSURE_BYTES = 704512
SMALL_KEY_BYTES = 49152
LIGHT_ANCHOR_BYTES = 40960
UNCONDITIONAL_ONES = 2
STEP_THRESHOLD = 16 * 8 * 120
SMALL_INTER_BYTES = 8192
MERGE_CREDIT = 5
MAX_FROZEN_LENGTH = (1 << 19) - 1
MOTION_PRESSURE_BYTES = 17408
MOTION_REFRESH_BYTES = 22528
MATRIX = np.asarray(ac_inverse.KERNEL, np.int32)
V, U = zip(*ac_inverse.SCAN[1:N])
ORDER = tuple(y*120+x for x,y,_ in positions())


def transform(raw):
    if len(raw) != FRAME:
        raise ValueError("Expected one padded I420 picture")
    planes = []
    for p, side in enumerate((16, 8, 8)):
        start = 0 if not p else 2088960 + (p-1)*522240
        samples = np.frombuffer(raw, 'u1', 8160*side*side, start)
        samples = samples.reshape(68, side, 120, side).transpose(0, 2, 1, 3)
        sums = samples.sum((2, 3), dtype=np.int32).ravel()
        planes.append((sums+side*side//2)//(side*side))
        if p == 0:
            ysum = sums
            ac = blocks(raw, N).reshape(8160,N-1).astype(np.int32)
    return np.stack(planes, 1), ysum, ac


def reconstruct(dc, ac):
    """Vectorized staged inverse including both AV2 rounding operations."""
    q = np.zeros((len(dc),8,8), np.int32)
    q[:,0,0] = dc
    q[:,V,U] = ac
    mid = ((49*q @ MATRIX[:8]+32)>>6).clip(-32768,32767)
    return ((MATRIX[:8].T @ mid+4096)>>13).clip(-256,255)


def signed_round(x, divisor):
    return np.sign(x)*((np.abs(x)+divisor//2)//divisor)


def key_luma(ysum, ac):
    # In the absence of first-pass clipping, DC adds an integer constant
    # in every column. Fall back to the exact scalar transform on overflow.
    q = np.zeros((8160,8,8), np.int32)
    q[:,V,U] = ac
    mid = (49*q @ MATRIX[:8]+32)>>6
    raw = MATRIX[:8].T @ mid
    dc = np.empty(8160, np.int32)
    image = np.empty((8160,16,16), np.uint8)
    bottom, right = [0]*8160, [0]*8160
    for j in ORDER:
        p = ac_inverse.predict(bottom[j-120] if j >= 120 else None,
                               right[j-1] if j%120 else None)
        delta = int(ysum[j]) - p*256
        value = (abs(delta)+49)//98
        if delta < 0:
            value = -value
        dc[j] = value
        dc_row = mid[j,0]+49*value
        if dc_row.max() > 32767 or dc_row.min() < -32768:
            image[j] = np.frombuffer(ac_inverse.inverse(p,value,ac[j].tolist()), 'u1').reshape(16,16)
        else:
            image[j] = (((raw[j]+(p<<13)+64*49*value+4096)>>13).clip(0,255))
        bottom[j],right[j] = int(image[j,-1].sum()),int(image[j,:,-1].sum())
    return dc, image


def visible(luma, uv):
    y = luma.reshape(68,120,16,16).transpose(0,2,1,3).reshape(1088,1920)
    chroma = uv.astype('u1').T.reshape(2,68,120).repeat(8,1).repeat(8,2)
    return y[:1080].astype('u1').tobytes()+chroma[:,:540].tobytes()


class ACEncoder:
    def __init__(self, deadzone=2, *, ac_deadzone=3, limit=25, boost=32, motion=False,
                 burst=False, detail=False, adaptive=False):
        if adaptive and not detail:
            raise ValueError("adaptive requires the detail profile")
        self.adaptive = adaptive
        if detail and not burst:
            raise ValueError("detail requires the rolling burst profile")
        if burst and not motion:
            raise ValueError("burst requires the Q128 motion profile")
        self.index = 0
        self.motion = motion
        self.burst = burst
        self.detail = detail
        self.last_top = None
        self.previous_inter = 0
        self.recent = deque(maxlen=RECENT_TILES)
        self.deadzone = deadzone
        self.ac_deadzone = ac_deadzone
        self.limit = limit
        self.boost = boost

    def encode(self, raw):
        from encoder import symbols
        means, ysum, ac = transform(raw)
        if self.detail:
            # Match the four 480-pixel regions of the first eight rows.
            top = np.frombuffer(raw, 'u1', 8*1920).reshape(8,4,480)[:,:,::4].sum((0,2),dtype=np.int32)
            if self.last_top is not None:
                step = top - self.last_top
                if step.min() >= STEP_THRESHOLD or step.max() <= -STEP_THRESHOLD:
                    self.index = 0
            self.last_top = top
        idx = self.index
        recent_bytes = sum(self.recent)
        if self.boost:
            ac = (ac+signed_round(ac,self.boost)).clip(-127,127)
        if idx == 0:
            # A 2-bit map stores 0, +1, -1 or an exception in scan order.
            # Every larger retained value consumes one byte of the spill RAM.
            limit = min(REDUCED_KEY_LIMIT, self.limit) if recent_bytes >= KEY_PRESSURE_BYTES else self.limit
            trim = np.arange(N-1) >= limit
            if self.detail:
                # Match the causal scan. A strong coefficient unlocks later
                # unit levels in this block, never the ones that preceded it.
                texture = np.maximum.accumulate(np.abs(ac) > 1, axis=1)
                trim = trim | ((np.arange(N-1) >= UNCONDITIONAL_ONES) & ~texture)
            ac[(np.abs(ac) == 1) & trim] = 0
            order = np.asarray(ORDER)
            stream = ac[order]
            large = np.abs(stream)>1
            self.spill = min(int(large.sum()),SPILL)
            overflow = large & (large.ravel().cumsum().reshape(stream.shape)>SPILL)
            stream[overflow] = np.sign(stream[overflow])
            ac[order] = stream
            ydc, image = key_luma(ysum, ac)
            uv = means[:,1:]
            left, above = np.roll(uv,1,0),np.roll(uv,120,0)
            pred = (above+left+1)//2
            pred[::120] = above[::120]
            pred[:120] = left[:120]
            pred[0] = 128
            uvdc = signed_round((uv-pred)*64,49)
            self.anchor = means, ac, image
            self.stable = True
            self.pressure = False
        else:
            ref, prev, anchor = self.anchor
            delta = means-ref
            changes = int((np.abs(delta[:,0])>=6).sum())
            scale = 4 if self.motion else 1
            if self.motion:
                # Q128 has exactly four times the dequantization step of Q80.
                pressure = self.pressure or recent_bytes >= INTER_PRESSURE_BYTES
                active = np.abs(delta[:,0]) >= (6 if pressure else 3)
                # On the second inter following two small tiles, preserve
                # fine DC differences and the first two AC scan positions.
                protected = (self.burst and idx == 2 and self.recent[-1] < SMALL_INTER_BYTES
                             and not pressure and self.cost < SMALL_KEY_BYTES)
                threshold = (np.where(np.arange(N-1) < 2, 1, 2) if protected else
                             np.where(active[:,None], 2, 3))
                y_limit = 1 if protected else self.deadzone
                uv_limit = 6 if pressure else 3
                delta[np.abs(delta) <= [y_limit,uv_limit,uv_limit]] = 0
                diff = ac - prev
                ac = signed_round(diff, 4)
                ac[np.abs(diff) <= threshold] = 0
            else:
                delta[np.abs(delta)<=self.deadzone] = 0
                ac = (ac-prev).clip(-127,127)
                ac[np.abs(ac)<=self.ac_deadzone] = 0
            ydc = signed_round(delta[:,0]*(128//scale),49)
            uvdc = signed_round(delta[:,1:]*(64//scale),49)
            uv = (ref[:,1:] + ((uvdc*49*scale+32)>>6)).clip(0,255)
            image = anchor.copy()
            nz = np.flatnonzero((ydc != 0) | np.any(ac,axis=1))
            if nz.size:
                image[nz] = (anchor[nz]+reconstruct(ydc[nz]*scale,ac[nz]*scale)).clip(0,255)
        blocks = np.column_stack((ydc,uvdc,ac))
        levels = [tuple(row) for row in blocks.tolist()]
        tile = av2_range.encode(symbols(levels, idx == 0, qctx=int(self.motion and idx != 0),
                                        burst=self.burst))
        length = len(tile)
        if self.adaptive:
            # Keep the exact size for comparison with detail. av2_range's
            # COUNT_ONLY port saturates before the controller adds skip credit.
            self.frozen_bytes = length
            length = min(length, MAX_FROZEN_LENGTH)
        self.control_cost = length
        if self.burst:
            # Only uncompensated lengths enter the sliding history, across keys.
            # Credit the omitted syntax for stable, pressure and refresh tests.
            self.recent.append(length)
            if idx:
                active_sb = blocks.reshape(17,4,30,4,-1).any(axis=(1,3,4))
                self.control_cost += MERGE_CREDIT * int((~active_sb).sum())
        self.index += 1
        if not idx:
            self.cost = length
            self.previous_inter = 0
        else:
            self.stable &= changes <= 408 and 20*self.control_cost <= 11*self.cost
            # Rising cost across two expensive inters after a small key can
            # signal a newly exposed background. Keep the existing budget
            # guard and require four inters before an extra refresh.
            expensive = self.motion and self.control_cost >= MOTION_PRESSURE_BYTES
            refresh = (self.detail and self.index >= 5 and self.pressure and expensive
                       and self.control_cost > self.previous_inter and self.cost < LIGHT_ANCHOR_BYTES
                       and recent_bytes < KEY_PRESSURE_BYTES)
            self.previous_inter = self.control_cost & MAX_FROZEN_LENGTH
            self.pressure = expensive
            if (refresh or self.control_cost >= (MOTION_REFRESH_BYTES if self.motion else 32768)
                    or self.index >= (120 if self.stable else 30)):
                self.index = 0
        # The packet carries the actual adaptive tile, never the frozen cost.
        if self.adaptive:
            tile = av2_range.encode(symbols(levels, idx == 0, qctx=int(idx != 0),
                                            burst=True, adaptive=True))
        native = packet(tile, idx, ac=True, motion=self.motion, adaptive=self.adaptive)
        return idx, tile, native, visible(image,uv)
