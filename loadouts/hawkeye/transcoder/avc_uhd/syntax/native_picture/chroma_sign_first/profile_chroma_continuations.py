#!/usr/bin/env python3
"""Census original Sony VCL4 chroma coefficients and SIGN-to-FIRST continuations."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "issue_schedule"))
from profile_vcl4_issue import IssueTrace, VECTORS_SHA, replay, row


class ChromaTrace(IssueTrace):
    def __init__(self, arithmetic):
        super().__init__(arithmetic)
        self.block = None
        self.levels = 0
        self.sizes = {name: Counter() for name in ("dc", "ac")}
        self.decisions = Counter()
        self.decision_hash = sha256()

    def finish_block(self):
        if self.block is not None:
            limit = 4 if self.block == "dc" else 15
            row.require(1 <= self.levels <= limit, f"original {self.block} level count exceeds its scan")
            self.sizes[self.block][self.levels] += 1
        self.block = None
        self.levels = 0

    def append(self, event):
        mode, context = event[1], self.context
        if mode == self.decision and 257 <= context <= 275:
            family = "dc" if context <= 265 else "ac"
            first = context <= (261 if family == "dc" else 270)
            self.decisions[family] += 1
            columns = (context, event[4], event[6], event[7], event[-3], event[-2], event[-1] % 65536)
            self.decision_hash.update((" ".join(map(str, columns)) + "\n").encode())
            if first:
                row.require(self.block is None or (self.block == family and self.previous_mode == self.bypass),
                            "within-block chroma FIRST did not follow the preceding SIGN")
                self.block = family
                self.levels += 1
            else:
                row.require(self.block == family and self.levels != 0, "chroma unary decision has no coefficient owner")
        elif mode in (self.decision, self.terminate):
            self.finish_block()
        super().append(event)

    def result(self):
        self.finish_block()
        families = {}
        for name, sizes in self.sizes.items():
            blocks = sum(sizes.values())
            levels = sum(size * count for size, count in sizes.items())
            families[name] = {"coded_blocks": blocks, "coefficients": levels, "within_block_continuations": levels - blocks,
                              "decision_rows": self.decisions[name], "coefficients_per_coded_block": dict(sorted(sizes.items()))}
        result = super().result()
        row.require(sum(family["within_block_continuations"] for family in families.values()) ==
                    result["sign_to_level_decision_edges"]["chroma"], "chroma continuation counts differ")
        return {**result, "chroma_families": families, "chroma_decision_trace_sha256": self.decision_hash.hexdigest()}


def profile(vectors, source):
    row.require(row.digest(vectors) == VECTORS_SHA, "expected the unchanged Sony AU0 fixture")
    return {"vectors_sha256": VECTORS_SHA, **replay(vectors, source, trace_factory=ChromaTrace)}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("vectors", type=Path)
    parser.add_argument("ffmpeg_source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = profile(args.vectors, args.ffmpeg_source)
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(result["chroma_families"], flush=True)
