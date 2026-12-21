#!/usr/bin/env python3
"""Trace the two adjacent coded intra blocks in the original Sony P slice."""

import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "intra_chroma"))
import probe_p_intra_chroma as prior


def instrument(source):
    source = prior.instrument(source)
    selector = prior.first.TARGET.replace("== 63", "== 58").replace("== 4", "== 11")
    cursor = 0
    while True:
        begin = source.find("if (" + selector + ")", cursor)
        if begin < 0:
            break
        end = source.index("\n}\n", begin) + 3
        duplicate = source[begin:end].replace("== 58", "== 59", 1).replace("HAWKEYE_P_I8_2698 ", "HAWKEYE_P_I8_2699 ")
        source = source[:end] + duplicate + source[end:]
        cursor = end + len(duplicate)
    return source


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    print(prior.first.probe(args.work, args.archive, args.prefix, 15, modify_cabac=instrument))
