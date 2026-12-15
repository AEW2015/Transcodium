#!/usr/bin/env python3
"""Check saved I420 or per-frame digests of the SCU200 diagnostic bars."""
import argparse
from contextlib import nullcontext
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

W, H, CODED = 1920, 1080, 1088
Y_BYTES = W * CODED
FRAME_BYTES = Y_BYTES * 3 // 2
HZ, PERIOD = 187_500_000, 2679 * 2334


@lru_cache(maxsize=8)
def mosaic(odd, phase):
    """Sensor samples after the 54-pixel crop and black subtraction."""
    samples = []
    for x in range(W):
        bar = (x+54) // 256
        if phase >= 0 and x//32 == phase:
            bar = 7-bar
        if odd == (x & 1):
            if odd:
                value = 160 if bar & 1 else 1152
            else:
                value = 432 if bar & 2 else 3072
        else:
            value = 448 if bar & 4 else 3216
        samples.append(value)
    # Extend by reflection without changing phase.
    return [samples[1], *samples, samples[-2]]


def gain(channel, scale):
    return min(255, ((channel >> 4) * scale + 32) >> 6)


@lru_cache(maxsize=384)
def interpolate(odd, above, current, below):
    """Scalar 3x3 bilinear RGGB, calibrated gain, BT.709 and 4:2:2."""
    top = mosaic(1-odd, above)
    row = mosaic(odd, current)
    bottom = mosaic(1-odd, below)
    result = bytearray()
    for i in range(1, W+1):
        c = row[i]
        h = row[i-1] + row[i+1]
        v = top[i] + bottom[i]
        if (i-1) % 2 == odd:
            d = top[i-1] + top[i+1] + bottom[i-1] + bottom[i+1]
            g = (h+v+2)//4
            r, b = ((d+2)//4, c) if odd else (c, (d+2)//4)
        else:
            g = c
            r, b = ((v+1)//2, (h+1)//2) if odd else ((h+1)//2, (v+1)//2)
        r, g, b = gain(r,67), gain(g,64), gain(b,179)
        y = min(235, max(16, 16 + (47*r + 157*g + 16*b + 128)//256))
        if i % 2:
            r0, g0, b0, y0 = r, g, b, y
        else:
            sr, sg, sb = r+r0, g+g0, b+b0
            cb = min(240, max(16, 128 + (-26*sr - 86*sg + 112*sb + 256)//512))
            cr = min(240, max(16, 128 + (112*sr - 102*sg - 10*sb + 256)//512))
            result.extend((y0,cb,y,cr))
    return bytes(result)


def yuyv_row(phase, y):
    return interpolate(y%2, *(phase if 512 <= row < 544 else -1 for row in (y-1,y,y+1)))


@lru_cache(maxsize=256)
def planar_pair(a, b):
    def chroma(i):
        return bytes((u+v+1)//2 for u,v in zip(a[i::4], b[i::4]))
    return a[::2] + b[::2], chroma(1), chroma(3)


def expected_frame(phase):
    # Only line pairs touching the moving patch differ from the background.
    base = planar_pair(yuyv_row(phase,0), yuyv_row(phase,1))
    middle = [planar_pair(yuyv_row(phase,y), yuyv_row(phase,y+1)) for y in range(510,546,2)]
    return b''.join(base[p]*255 + b''.join(rows[p] for rows in middle) + base[p]*267 +
                    bytes([128]) * (8*W if p == 0 else 2*W) for p in range(3))


@lru_cache(maxsize=60)
def expected_digest(phase):
    return sha256(expected_frame(phase)).hexdigest()


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def infer_phase(frame):
    background = yuyv_row(-1,528)[::2]
    active = [k for k in range(60) if frame[528*W+32*k+16] != background[32*k+16]]
    require(len(active) == 1, f"Expected one inverted marker, detected {active}")
    return active[0]


def compare(frame, phase):
    expected = expected_frame(phase)
    if frame == expected:
        return
    pos = next(i for i, (a,b) in enumerate(zip(frame,expected)) if a != b)
    for plane, offset, width, visible in (("V",Y_BYTES*5//4,W//2,H//2),
                                           ("U",Y_BYTES,W//2,H//2),("Y",0,W,H)):
        if pos >= offset:
            y, x = divmod(pos-offset,width)
            region = "padding" if y >= visible else "visible"
            raise ValueError(f"{plane} {region} x={x} y={y} expected={expected[pos]} actual={frame[pos]}")


def check(path, evidence, result, period=PERIOD):
    path = path / "manifest.json" if path.is_dir() else path
    manifest = json.loads(path.read_text())
    require(manifest["schema_version"] == 2 and manifest["capture_clock"] == "sensor"
            and manifest["time_base"] == [1,HZ], "Expected sensor-clock schema 2 at 187.5 MHz")
    frames = manifest["frames"]
    require(len(frames) >= 2, "Need at least two frames to verify cadence and motion")
    source = path.parent / manifest["reference_path"] if manifest["reference_path"] else None
    if source:
        require(source.stat().st_size == FRAME_BYTES*len(frames), "Raw length differs from frame count")
    first = frames[0]
    epoch, first_id, first_tick = first["epoch"], first["frame_id"], first["capture_timestamp"]
    require(min(epoch, first_id, first_tick) >= 0, "Negative epoch, ID or timestamp")
    events = None
    events_path = evidence or path.parent / "pairs.jsonl"
    if evidence or events_path.exists():
        events = [json.loads(line) for line in events_path.read_text().splitlines()]
        require(len(events) == len(frames)+1 and events[-1]["type"] == "summary",
                "Event stream count or summary mismatch")
    result.update(frames=len(frames), first_id=first_id, epoch=epoch, paired_events=events is not None)
    result["comparison"] = "I420" if source else "I420 SHA-256"
    if not source:
        require(events and "raw_sha256" in events[0], "Use --save-raw or --raw-sha256 during capture")
        phases = {expected_digest(p): p for p in range(60)}
        require(events[0]["raw_sha256"] in phases, "Unknown first marker digest")
        phase = phases[events[0]["raw_sha256"]]
        result["first_marker_phase"] = phase
    with source.open("rb") if source else nullcontext() as raw:
        for i, meta in enumerate(frames):
            result["checking_frame"] = i
            tick = first_tick + period*i
            require((meta["epoch"],meta["frame_id"]) == (epoch,first_id+i), "Nonconsecutive frame ID or epoch change")
            require((meta["capture_timestamp_hz"],meta["capture_timestamp"],meta["pts"]) ==
                    (HZ,tick,period*i), "Capture tick, frequency or PTS mismatch")
            require(meta["reference_offset"] == (FRAME_BYTES*i if source else None), "Wrong reference offset")
            require(meta["av1_packet_bytes"] > 0, "Empty AV1 packet")
            if events is not None:
                want = dict(type="pair",epoch=epoch,sensor_frame_id=first_id+i,raw_frame_id=first_id+i,
                            av1_frame_id=first_id+i,capture_timestamp_ns=tick*1_000_000_000//HZ,
                            width=W,height=H,coded_height=CODED,raw_bytes=FRAME_BYTES,
                            av1_bytes=meta["av1_packet_bytes"],raw_complete=True,av1_complete=True,decoded=True)
                for key, value in want.items():
                    require(events[i][key] == value, f"Bad pair event field {key}")
            if raw:
                frame = raw.read(FRAME_BYTES)
                require(len(frame) == FRAME_BYTES, "Truncated I420")
                if i == 0:
                    phase = infer_phase(frame)
                    result["first_marker_phase"] = phase
                compare(frame, (phase+i)%60)
            if not raw or (events and "raw_sha256" in events[i]):
                require(events[i]["raw_sha256"] == expected_digest((phase+i)%60), "Raw SHA-256 mismatch")
            result["checked_frames"] = i+1
    del result["checking_frame"]
    for counters in [manifest.get("counters",{})] + ([events[-1]] if events is not None else []):
        for key in ("capture_drops","sensor_id_gaps","pairing_drops","dma_drops","raw_overflows"):
            require(counters.get(key) in (None,0), f"Nonzero {key}")
        if "decoded" in counters:
            require(counters["decoded"] == len(frames), "Decode count mismatch")
    result.update(ok=True,last_id=frames[-1]["frame_id"],ticks_per_frame=period,
                  sensor_fps=HZ/period,last_marker_phase=(phase+len(frames)-1)%60,
                  raw_bytes_checked=len(frames)*FRAME_BYTES,
                  padding_bytes_checked=len(frames)*W*(CODED-H)*3//2)


def frame_ticks(period_multiplier):
    # Zero selects the 30 Hz generator with its truncated final blank line.
    return HZ // 30 if period_multiplier == 0 else PERIOD * period_multiplier


def add_period_options(parser):
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--half-rate", dest="period_multiplier", action="store_const", const=2,
                         help="expect the previous 4668-line CPR3 trial")
    options.add_argument("--period-multiplier", type=int, default=1, choices=range(1,17),
                         help="expected multiple of the 2334-line frame period (8 for serial, 5 for wide)")
    options.add_argument("--exact-30", dest="period_multiplier", action="store_const", const=0,
                         help="expect 6,250,000 clocks between RAW12 frames")
    parser.set_defaults(period_multiplier=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="capture directory or manifest.json")
    parser.add_argument("--evidence-path", type=Path, help="override pairs.jsonl location")
    add_period_options(parser)
    args = parser.parse_args()
    result = dict(ok=False, checked_frames=0)
    try:
        check(args.capture, args.evidence_path, result, frame_ticks(args.period_multiplier))
    except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
        result["error"] = str(exc)
    print(json.dumps(result,indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
