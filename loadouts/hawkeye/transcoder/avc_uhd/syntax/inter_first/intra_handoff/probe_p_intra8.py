#!/usr/bin/env python3
"""Trace the embedded I_8x8 handoff in the original Sony AU3 P slice."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "raster"))
from probe_p_raster import probe, replace


TARGET = "sl->mb_x == 63 && sl->mb_y == 4 && sl->slice_type_nos == AV_PICTURE_TYPE_P && sl->poc_lsb == 3"
TRACE = r"""
if (TARGET) {
    const CABACContext *c = &sl->cabac;
    const int bits = 8 * (c->bytestream - c->bytestream_start) + __builtin_ctz((unsigned)c->low) - CABAC_BITS;
    av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_P_I8 LABEL %d %d %d DETAILS\n",
           bits, c->range, c->low >> (CABAC_BITS + 1), ARGS);
}
"""


def add_trace(source, marker, label, values):
    details = "%d " * len(values)
    trace = TRACE.replace("TARGET", TARGET).replace("LABEL", label)
    trace = trace.replace("DETAILS", details.rstrip()).replace("ARGS", ", ".join(values))
    return replace(source, marker, marker + trace)


def instrument(source):
    source = add_trace(source, "                mb_type |= MB_TYPE_8x8DCT;\n",
                       "transform", ["sl->neighbor_transform_size", "sl->top_samples_available",
                                     "sl->left_samples_available", "sl->topleft_samples_available",
                                     "sl->topright_samples_available"])
    source = add_trace(source, "                    fill_rectangle(&sl->intra4x4_pred_mode_cache[scan8[i]], 2, 2, 8, mode, 1);\n",
                       "luma", ["i / 4", "pred", "mode"])
    return add_trace(source, "            sl->chroma_pred_mode = pred_mode;\n",
                     "chroma", ["h->chroma_pred_mode_table[mb_xy]", "pred_mode"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    print(probe(args.work, args.archive, args.prefix, 4, modify_cabac=instrument))
