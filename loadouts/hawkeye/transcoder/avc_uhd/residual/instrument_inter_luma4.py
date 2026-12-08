#!/usr/bin/env python3
"""Add an original MB8674 category-2 trace to the pinned Sony P FFmpeg oracle."""

from argparse import ArgumentParser
from pathlib import Path


ORIGINAL = """    /* read coded block flag */
    if( (cat != 5 || CHROMA444(h)) && get_cabac( &sl->cabac, &sl->cabac_state[get_cabac_cbf_ctx(sl, cat, n, max_coeff, 0)]) == 0) {"""
TRACE = r"""    /* read coded block flag */
    const int has_cbf = cat != 5 || CHROMA444(h);
    const int context = has_cbf ? get_cabac_cbf_ctx(sl, cat, n, max_coeff, 0) : 0;
    if (cat == 2 && n == 0 && sl->mb_x == 34 && sl->mb_y == 36 && sl->poc_lsb == 3 &&
        sl->slice_type_nos == AV_PICTURE_TYPE_P) {
        const CABACContext *c = &sl->cabac;
        const int bits = 8 * (c->bytestream - c->bytestream_start) + __builtin_ctz((unsigned)c->low) - CABAC_BITS;
        char states[921];
        const char hex[] = "0123456789abcdef";
        for (int i = 0; i < 460; i++) {
            states[2*i] = hex[sl->cabac_state[i] >> 4];
            states[2*i+1] = hex[sl->cabac_state[i] & 15];
        }
        states[920] = 0;
        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_MB8674_LUMA4_SEED %d %d %d %s\n",
               bits, c->range, c->low >> (CABAC_BITS + 1), states);
        char weights[33];
        for (int i = 0; i < 16; i++) {
            const uint8_t weight = h->ps.pps->scaling_matrix4[3][i];
            weights[2*i] = hex[weight >> 4];
            weights[2*i+1] = hex[weight & 15];
        }
        weights[32] = 0;
        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_MB8674_LUMA4_WEIGHTS %d %s\n", sl->qscale, weights);
    }
    const int before = has_cbf ? sl->cabac_state[context] : 0;
    const int coded = !has_cbf || get_cabac(&sl->cabac, &sl->cabac_state[context]);
    if (cat == 2 && sl->mb_x == 34 && sl->mb_y == 36 && sl->poc_lsb == 3 &&
        sl->slice_type_nos == AV_PICTURE_TYPE_P) {
        const CABACContext *c = &sl->cabac;
        const int bits = 8 * (c->bytestream - c->bytestream_start) + __builtin_ctz((unsigned)c->low) - CABAC_BITS;
        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_MB8674_CBF %d %d %d %d %d %d %d %d %d %d\n",
               n, context, before, coded, sl->cabac_state[context], bits, c->range, c->low >> (CABAC_BITS + 1),
               sl->non_zero_count_cache[scan8[n] - 1], sl->non_zero_count_cache[scan8[n] - 8]);
    }
    if (!coded) {"""


def instrument(source):
    if source.count(ORIGINAL) != 1:
        raise ValueError("expected one original FFmpeg coded-block flag site")
    return source.replace(ORIGINAL, TRACE)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("p_picture_h264_cabac", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    updated = instrument(args.p_picture_h264_cabac.read_text())
    with args.output.open("x") as stream:
        stream.write(updated)
