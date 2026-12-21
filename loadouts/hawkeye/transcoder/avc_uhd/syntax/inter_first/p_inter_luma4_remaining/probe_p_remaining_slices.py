#!/usr/bin/env python3
"""Trace every remaining original Sony AU3 P slice and its three intra blocks."""

import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "p_slice_restart"))
import probe_p_picture as picture

LAST_ROW = 134
DETAIL = picture.raster.SELECTION.replace("<= 1", f"<= {LAST_ROW}", 1)
INTRA_ADDRESSES = (12240,16327,17044)


def instrument(source):
    source = picture.instrument(source.replace(DETAIL, picture.DETAIL))
    base_selector = picture.first_slice.prior.prior.first.TARGET
    cursor = 0
    while True:
        begin = source.find("if (" + base_selector + ")", cursor)
        if begin < 0:
            break
        end = source.index("\n}\n", begin) + 3
        additions = []
        for address in INTRA_ADDRESSES:
            x,y = address%240,address//240
            selector = base_selector.replace("sl->mb_x == 63", f"sl->mb_x == {x}").replace("sl->mb_y == 4", f"sl->mb_y == {y}")
            additions.append(source[begin:end].replace(base_selector,selector).replace("HAWKEYE_P_I8 ", f"HAWKEYE_P_I8_{address} "))
        extra = "".join(additions)
        source = source[:end] + extra + source[end:]
        cursor = end + len(extra)
    return source.replace(picture.DETAIL, DETAIL)


def probe(work,archive,prefix):
    return picture.raster.probe(work,archive,prefix,LAST_ROW,modify_cabac=instrument,allow_later_rows=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "prefix"):
        parser.add_argument(name,type=lambda value:Path(value).resolve())
    args = parser.parse_args()
    args.work.mkdir(mode=0o700,parents=True)
    print(probe(args.work,args.archive,args.prefix))
