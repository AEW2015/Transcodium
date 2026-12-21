#!/usr/bin/env python3
"""Trace all four intra handoffs in the first original Sony P slice."""

import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "intra_adjacent"))
import probe_p_intra_adjacent as prior


def instrument(source):
    source = prior.instrument(source)
    selector = prior.prior.first.TARGET
    cursor = 0
    while True:
        begin = source.find("if (" + selector + ")", cursor)
        if begin < 0:
            break
        end = source.index("\n}\n", begin) + 3
        duplicate = source[begin:end].replace("== 63", "== 3", 1).replace("== 4", "== 12", 1)
        duplicate = duplicate.replace("HAWKEYE_P_I8 ", "HAWKEYE_P_I8_2883 ")
        source = source[:end] + duplicate + source[end:]
        cursor = end + len(duplicate)
    return source


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    print(prior.prior.first.probe(args.work, args.archive, args.prefix, 15, modify_cabac=instrument))
