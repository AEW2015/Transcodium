#!/usr/bin/env python3
"""Trace native P residuals through the original third Sony AU3 VCL slice."""

import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "p_slice_restart"))
import probe_p_picture as picture

LAST_ROW = 49
DETAIL = picture.raster.SELECTION.replace("<= 1", f"<= {LAST_ROW}", 1)


def instrument(source):
    source = picture.instrument(source.replace(DETAIL, picture.DETAIL))
    return source.replace(picture.DETAIL, DETAIL)


def probe(work, archive, prefix):
    return picture.raster.probe(work, archive, prefix, LAST_ROW, modify_cabac=instrument, allow_later_rows=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    print(probe(args.work, args.archive, args.prefix))
