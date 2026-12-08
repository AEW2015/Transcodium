"""Independent FFmpeg probe for the exact first Sony I slice."""

from collections import defaultdict
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "native_row"))
import test_sony_native_row as row


COUNT = 3840


def probe(archive, work, jobs, access_unit):
    def includes_first_slice(text):
        return row.replace(text, "relative >= 0 && relative < 2",
                           (f"sl->resync_mb_x == 0 && sl->resync_mb_y == 0 && "
                            f"relative >= 0 && relative < {COUNT}"))

    reference = row.coefficient_reference
    saved_cabac, saved_end = reference.CABAC_HELPERS, reference.END_TAP
    reference.CABAC_HELPERS = includes_first_slice(saved_cabac)
    reference.END_TAP = row.replace(saved_end, "if (current >= first && current < first + 2)",
                                    f"if (first == 0 && current >= first && current < {COUNT})")
    try:
        ffmpeg, hashes = reference.build(archive, work, jobs)
    finally:
        reference.CABAC_HELPERS, reference.END_TAP = saved_cabac, saved_end
    trace_path = work / "ffmpeg-first-slice.log"
    row.command([ffmpeg, "-hide_banner", "-nostdin", "-v", "info", "-xerror", "-threads", "1", "-f", "h264",
                 "-i", access_unit.resolve(), "-map", "0:v:0", "-frames:v", "1", "-f", "null", "-"], work, trace_path)
    groups = defaultdict(list)
    for instance, kind, values in row.TRACE_ROW.findall(trace_path.read_text()):
        groups[instance].append((kind, tuple(map(int, values.split()))))
    row.require(groups and all(records == next(iter(groups.values())) for records in groups.values()),
                "FFmpeg instances differed across the actual first slice")
    syntax, coefficients, endings = {}, defaultdict(dict), {}
    for kind, values in next(iter(groups.values())):
        if kind == "HEADER":
            address, *fields = values
            row.require(address not in syntax, "duplicate source macroblock header")
            syntax[address] = fields
        elif kind == "LEVEL":
            address, cat, block, scan, level = values
            key = cat, block, scan
            row.require(key not in coefficients[address], "duplicate FFmpeg signed level")
            coefficients[address][key] = level
        else:
            start, address, flag = values
            row.require(start == 0 and address not in endings, "unexpected source terminate observation")
            endings[address] = flag
    row.require(set(syntax) == set(endings) == set(range(COUNT)) and set(coefficients) <= set(syntax),
                "the independent decoder did not observe the complete first slice")
    row.require({address for address, flag in endings.items() if flag} == {COUNT - 1},
                "unexpected actual asserted terminate location")
    normalized = [{"header": syntax[address], "end": endings[address],
                   "levels": [[*key, level] for key, level in sorted(coefficients[address].items())]}
                  for address in range(COUNT)]
    path = work / "stock-first-slice-entropy.json"
    path.write_text(json.dumps(normalized, separators=(",", ":")) + "\n")
    return normalized, row.digest(path), hashes
