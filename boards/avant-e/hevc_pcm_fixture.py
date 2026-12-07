#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Independent HEVC Main 1080p I_PCM byte oracle and fixed header generator."""

import argparse
from pathlib import Path
import sys

COVERAGE = Path(__file__).resolve().parents[1] / "scu200" / "source" / "tests" / "codec-coverage"
sys.path.insert(0, str(COVERAGE))
from avc_fixture import COLUMNS, ROWS, escape, frames, packed, ue

START = bytes.fromhex("00000001")
# The HEVC range-LPS table's fourth column, starting at pStateIdx 15.
LPS = (
    110, 104, 99, 94, 89, 85, 80, 76, 72, 69, 65, 62, 59, 56, 53, 50,
    48, 45, 43, 41, 39, 37, 35, 33, 31, 30, 28, 27, 25, 24, 23, 22,
    21, 20, 19, 18, 17, 16, 15, 14, 14, 13, 12, 12, 11, 11, 10, 9,
)
PCM_BYTES = COLUMNS * ROWS * 384


def se(value):
    return ue(2 * abs(value) - (value > 0))


def nal(nal_type, rbsp):
    return START + bytes([2 * nal_type, 1]) + escape(rbsp)


def prefix():
    # Main profile, High tier, level 6.2. Progressive 8-bit 4:2:0.
    ptl = f"{0:02b}1{1:05b}{0x40000000:032b}1011{0:044b}{186:08b}"
    ordering = "0" + ue(0) * 3
    vps = "0000" "11" "000000" "000" "1" + "1" * 16 + ptl
    vps += ordering + "000000" + ue(0) + "00"
    # 1920x1088 coded, crop four 4:2:0 rows. Min and max coding block are 16.
    sps = "0000" "000" "1" + ptl + ue(0) + ue(1) + ue(1920) + ue(1088)
    sps += "1" + ue(0) * 3 + ue(4) + ue(0) * 3 + ordering
    sps += ue(1) + ue(0) + ue(0) + ue(2) + ue(0) * 2
    # Scaling lists, AMP and SAO disabled. PCM has 8-bit samples and a 16x16 CU.
    sps += "0001" "0111" "0111" + ue(1) + ue(0) + "1"
    sps += ue(0) + "00000"
    pps = ue(0) * 2 + "0000000" + ue(0) * 2 + se(0)
    pps += "000" + se(0) * 2 + "0000000" + "101" + "00" + ue(0) + "00"
    # IDR_N_LP, first slice, discard prior output, I slice and SliceQpY=51.
    slice_header = "11" + ue(0) + ue(2) + se(25)
    return (nal(32, packed(vps + "1")) + nal(33, packed(sps + "1")) +
            nal(34, packed(pps + "1")) + nal(20, packed(slice_header + "1")))


def pcm_start(index):
    # The only regular bin is part_mode=2Nx2N. At QP 51, I-slice init
    # value 184 gives MPS=1 and initial state 15. It saturates at 62.
    # Except for the first CTU, an end_of_slice_segment_flag=0 precedes it.
    coding_range = (510 if index == 0 else 508) - LPS[min(index, len(LPS) - 1)]
    return bytes([(coding_range - 2) // 2, 0x80])


def encode(samples):
    payload = bytearray()
    for index in range(COLUMNS * ROWS):
        payload.extend(pcm_start(index))
        payload.extend(samples[index * 384:(index + 1) * 384])
    # Arithmetic coding restarts after PCM. Terminate the final CTU.
    payload.extend(b"\xfe\x80")
    return prefix() + escape(payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("xb") as stream:
        for frame in frames(args.samples, PCM_BYTES):
            stream.write(encode(frame))


if __name__ == "__main__":
    main()
