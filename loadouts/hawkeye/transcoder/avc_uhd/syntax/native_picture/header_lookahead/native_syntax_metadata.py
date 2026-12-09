"""Extract exact syntax-row words and input-command opportunities from Sony AU0 VCL4."""

from collections import Counter
from hashlib import file_digest, sha256
from pathlib import Path
import re
import runpy
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "issue_schedule"))
from profile_vcl4_issue import VECTORS_SHA, native, row


class BinCount:
    def __init__(self):
        self.counts = Counter()

    def append(self, event):
        if event[0] != "C":
            raise ValueError("expected an original CABAC command event")
        self.counts[event[1]] += 1


def bottom_metadata(mb):
    coded = mb["coded"]
    modes = sum(mode << (4 * x) for x, mode in enumerate(mb["modes"][12:16])) if mb["tx8"] else 0x2222
    flags = [mb["type"] != 0, mb["tx8"], 0, mb["chroma_mode"] != 0,
             (mb["luma"] >> 2) & 1, (mb["luma"] >> 3) & 1, mb["chroma"] & 1, (mb["chroma"] >> 1) & 1,
             coded.get("y_dc", 0), *(coded[0, x, 3] for x in range(4)), coded[1, "dc"], coded[2, "dc"],
             *(coded[plane, x, 1] for plane in (1, 2) for x in range(2))]
    return modes | sum(value << (16 + bit) for bit, value in enumerate(flags))


def extract(vectors, source, words):
    with vectors.open("rb") as stream:
        row.require(file_digest(stream, "sha256").hexdigest() == VECTORS_SHA, "original AU0 vectors differ")
    arithmetic = runpy.run_path(str(row.REFERENCE))
    rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", row.TABLE.read_text())]
    tables, hashes = row.source_tables(source)
    counts = BinCount()
    header_sizes = []
    decisions, type_terminate = 0, 0
    with vectors.open() as stream, words.open("x") as output:
        for _ in range(3):
            fields = next(stream).split()
            for _ in range(int(fields[-1])):
                next(stream)
        fields = next(stream).split()
        au, first, qp, initial, _, start = map(int, fields[:6])
        rbsp, macroblocks = bytes.fromhex(fields[-2]), int(fields[-1])
        row.require((au, first, macroblocks) == (0, 12000, 4080), "original VCL4 inventory changed")
        decoder = row.Cabac(rbsp[start:], qp, rom, arithmetic)
        row.require(decoder.initial == initial, "original VCL4 CABAC seed changed")
        decoder.trace.events = counts
        above, previous = [None] * native.MB_COLS, None
        for offset in range(macroblocks):
            expected = tuple(map(int, next(stream).split(maxsplit=4)[:4]))
            local_y, x = divmod(offset, native.MB_COLS)
            left = previous if x else None
            before = counts.counts.copy()
            if local_y == 0:
                mb = row.syntax(decoder, left)
            else:
                mb = native.live.source_second_row.syntax(decoder, previous, left, above[x])
            header = counts.counts - before
            decisions += header[arithmetic["DECISION"]]
            type_terminate += header[arithmetic["TERMINATE"]]
            row.require(not header[arithmetic["BYPASS"]], "unexpected bypass in the original Sony header")
            header_sizes.append(sum(header.values()))
            if local_y == 0:
                _, mb["coded"] = row.residual(decoder, mb, left, tables)
            else:
                _, mb["coded"] = native.live.source_second_row.residual(decoder, mb, left, above[x], tables)
            stop = decoder.terminate()
            row.require(expected == (mb["tx8"], *decoder.position()) and stop == (offset + 1 == macroblocks),
                        f"original VCL4 macroblock arithmetic differs at {first + offset}")
            print(first + offset, f"{bottom_metadata(mb):09x}", header_sizes[-1], stop, file=output)
            above[x], previous = mb, mb

    row.require((decisions, type_terminate) == (53_220, 3_183), "source header command inventory changed")
    successors = header_sizes[1:]
    return {"input_vectors_sha256": VECTORS_SHA, "rbsp_sha256": sha256(rbsp).hexdigest(), "metadata_words_sha256": row.digest(words),
            "ffmpeg_source_sha256": hashes, "first_mb": first, "last_mb": first + macroblocks - 1,
            "macroblocks": macroblocks, "source_header_decisions": decisions, "source_type_terminates": type_terminate,
            "successor_min_header_commands": min(successors), "successor_max_header_commands": max(successors),
            "successor_header_command_histogram": dict(sorted(Counter(successors).items())),
            "fixed_windows_overlap_if_header_service_is_one_edge_per_bin": {
                str(window): sum(min(service, window) for service in successors) for window in (4, 8, 16, 32, 64)
            }}
