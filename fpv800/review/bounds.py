#!/usr/bin/env python3
"""Bandwidth demands and analytical bounds of the reviewed LPC7 adapters."""
import csv
import math
import sys

SHAPES = [(640, 360), (854, 480), (960, 540), (1280, 720), (1920, 1080)]
H2C, C2H = 783360 * 4, 131072 * 4
FREQ = 250000000
PAYLOAD_INTERVAL = 4  # DMA clocks per newly accepted 32-bit word


def table():
    for arch in ("A", "B"):
        for w, h in SHAPES:
            n = math.ceil(w/64) * math.ceil(h/64) * 16
            sessions = 1 if arch == "A" else math.ceil(n/1920)
            bpp = w*h*3//2
            floor = H2C//4 * PAYLOAD_INTERVAL / FREQ * sessions
            # The core interface uses 17 16-byte beats, of which 258 bytes
            # carry Y and U/V means. Compact profiles shorten the UV record
            # to a single 8-byte output beat in the physical adapter.
            record_in = 272 if arch == "B" else 0
            record_out = (264 if n > 1792 else 272) if arch == "B" else 0
            assert (n*384 if arch == "A" else 4 + min(1920, n)*656) <= H2C
            assert min(1920, n)*record_out+8192+16+16 <= C2H
            for fps in (30, 24, 20, 15):
                def mbps(byte_count):
                    return round(byte_count*fps/1e6, 5)
                yield dict(architecture=arch, width=w, height=h, fps=fps, blocks=n,
                           sessions=sessions, offer_raw_MB_s=mbps(bpp),
                           offer_h2c_MB_s=mbps(H2C*sessions), offer_c2h_MB_s=mbps(C2H*sessions),
                           ingress_min_ms=round(floor*1000, 6), ingress_max_fps=round(1/floor, 5),
                           ingress_alone_exceeds_period=floor > 1/fps,
                           one_last_slot_bytes=n*record_in,
                           last_read_inside_h2c_inter_MB_s=mbps(n*record_in),
                           last_write_inside_c2h_MB_s=mbps(n*record_out),
                           last_read_write_logical_inter_MB_s=mbps(n*record_in*2))


if __name__ == "__main__":
    rows = list(table())
    writer = csv.DictWriter(sys.stdout, fieldnames=rows[0])
    writer.writeheader()
    writer.writerows(rows)
