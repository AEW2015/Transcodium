#!/usr/bin/env python3
"""Trace both embedded intra blocks in the original Sony AU3 P slice."""

import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "intra_handoff"))
import probe_p_intra8 as first


def instrument(source):
    source = first.instrument(source)
    markers = (
        '                mb_type |= MB_TYPE_8x8DCT;\n',
        '                    fill_rectangle(&sl->intra4x4_pred_mode_cache[scan8[i]], 2, 2, 8, mode, 1);\n',
        '            sl->chroma_pred_mode = pred_mode;\n',
    )
    for marker in markers:
        begin = source.index(marker) + len(marker)
        end = source.index("\n}\n", begin) + 3
        duplicate = source[begin:end].replace(first.TARGET, first.TARGET.replace("== 63", "== 58").replace("== 4", "== 11"))
        duplicate = duplicate.replace("HAWKEYE_P_I8 ", "HAWKEYE_P_I8_2698 ")
        source = source[:end] + duplicate + source[end:]
    return source


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    print(first.probe(args.work, args.archive, args.prefix, 15, modify_cabac=instrument))
