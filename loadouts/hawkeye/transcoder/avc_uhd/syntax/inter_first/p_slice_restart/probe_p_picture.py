#!/usr/bin/env python3
"""Inventory the native Sony AU3 P picture and trace its first two slices in detail."""

import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "p_full_slice"))
import probe_p_full_slice as first_slice
import probe_p_raster as raster

DETAIL_LAST_ROW = 36
DETAIL = raster.SELECTION.replace("<= 1", f"<= {DETAIL_LAST_ROW}", 1)
PICTURE = "sl->slice_type_nos == AV_PICTURE_TYPE_P && sl->poc_lsb == 3"
PICTURE_TRANSFORM = r"""
    if (PICTURE) {
        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_P_PICTURE_TRANSFORM %d %d %d\n",
               ADDRESS, cbp, !!IS_8x8DCT(mb_type));
    }
""".replace("PICTURE", PICTURE, 1).replace("ADDRESS", raster.ADDRESS)


def instrument(source):
    source = first_slice.instrument(source)
    base_selector = first_slice.prior.prior.first.TARGET
    cursor = 0
    while True:
        begin = source.find("if (" + base_selector + ")", cursor)
        if begin < 0:
            break
        end = source.index("\n}\n", begin) + 3
        additions = []
        for address in (4383, 6496, 7449):
            x, y = address % 240, address // 240
            selector = base_selector.replace("== 63", f"== {x}", 1).replace("== 4", f"== {y}", 1)
            additions.append(source[begin:end].replace(base_selector, selector).replace("HAWKEYE_P_I8 ", f"HAWKEYE_P_I8_{address} "))
        extra = "".join(additions)
        source = source[:end] + extra + source[end:]
        cursor = end + len(extra)
    typed = raster.TYPE_TRACE.replace("sl->mb_x, type", f"{raster.ADDRESS}, type")
    subparts = raster.SUBPART_TRACE.replace("sl->mb_x, i,", f"{raster.ADDRESS}, i,")
    source = raster.replace(source, typed.replace(raster.P_ROW, DETAIL), typed.replace(raster.P_ROW, PICTURE))
    source = raster.replace(source, subparts.replace(raster.P_ROW, DETAIL), subparts.replace(raster.P_ROW, PICTURE))
    source = raster.replace(source, raster.SKIP_TRACE.replace(raster.SELECTION, DETAIL),
                            raster.SKIP_TRACE.replace(raster.SELECTION, PICTURE))
    marker = "    if (CHROMA444(h) && IS_8x8DCT(mb_type)){"
    return raster.replace(source, marker, PICTURE_TRANSFORM + marker)


def probe(work, archive, prefix):
    return raster.probe(work, archive, prefix, DETAIL_LAST_ROW, modify_cabac=instrument, allow_later_rows=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    print(probe(args.work, args.archive, args.prefix))
