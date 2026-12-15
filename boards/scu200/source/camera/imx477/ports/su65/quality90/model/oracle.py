#!/usr/bin/env python3
"""Build a one-tile Q80 oracle for capped Y and rounded-mean chroma."""
import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]/"fastworker"))
import quality as q


def transform(src, ycap, ccap, dead, avg, row_first, period=0):
    if period:
        # Keep absolute file indices and change both prediction and syntax
        # at each interval boundary. Every picture starts with fresh CDFs.
        start = src.index("    typedef struct", src.index("static void fixed_tile_picture("))
        end = src.index("    uint32_t length;", start)
        body = src[start:end]
        if body.count("frame != 0") != 2 or body.count("frame ?") != 2:
            raise ValueError("Unexpected fixed-tile prediction or syntax")
        body = body.replace("frame != 0", "inter_frame").replace("frame ?", "inter_frame ?")
        src = src[:start]+f"    const int inter_frame = frame % {period} != 0;\n"+body+src[end:]
    heading = "static void reconstruct_block("
    forward = "    if (n == 16) av1_fwd_txfm2d_16x16_c(residual, coeff, n, DCT_DCT, 8);"
    idx = src.index(forward, src.index(heading))
    src = src[:idx]+"""
    /* The fast chroma path takes a signed nearest mean, with ties up. Feed
       the corresponding 8x8 constant block to libaom, independent of RTL ROM. */
    int16_t constant[64];
    if (n == 8 && (%s)) {
        int sum = 0;
        for (int i = 0; i < 64; ++i) sum += residual[i];
        for (int i = 0; i < 64; ++i) constant[i] = (sum + 32) >> 6;
        residual = constant;
    }
    if (n == 16 && (%s)) {
        int16_t transposed[256];
        int32_t frequency[256];
        for (int i=0; i<256; i++) transposed[i] = residual[i%%16*16 + i/16];
        av1_fwd_txfm2d_16x16_c(transposed, frequency, n, DCT_DCT, 8);
        for (int i=0; i<256; i++) coeff[i] = frequency[i%%16*16 + i/16];
    } else """ % (avg, row_first)+src[idx:]
    idx = src.index("    for (int row = 0;", src.index(heading))
    end = src.index("    if (n == 16) av1_inv", idx)
    return src[:idx]+"""
    const int16_t *zig = get_scan(n == 16 ? TX_16X16 : TX_8X8, DCT_DCT)->scan;
    for (int i = 1; i < n*n; i++) {
        const int pos = zig[i];
        if (i >= (n == 16 ? %s : %s) || abs(coeff[pos]) < (%s))
            levels[pos] = dequant[pos] = 0;
    }
""" % (ycap, ccap, dead) + src[end:]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--y", type=int, default=28)
    p.add_argument("--dead", type=int, default=0)
    p.add_argument("--period", type=int, default=0,
                   help="Intra interval in pictures, 0 for initial intra only")
    p.add_argument("--out", type=Path, help="Default .oracle or .oracleN for period N")
    args = p.parse_args()
    if not 1 <= args.y <= 256 or args.dead < 0:
        p.error("Invalid luma cap or threshold")
    if args.period < 0:
        p.error("Invalid intra period")
    if args.out is None:
        args.out = HERE/(f".oracle{args.period}" if args.period else ".oracle")
    with TemporaryDirectory(dir=args.out.resolve().parent) as tmp:
        work = Path(tmp)
        q.build(work, lambda src: transform(src, args.y, 1, args.dead, 1, 0, args.period))
        (work/"sweep").replace(args.out)
    print(args.out, q.HOST["file_hash"](args.out))


if __name__ == "__main__":
    main()
