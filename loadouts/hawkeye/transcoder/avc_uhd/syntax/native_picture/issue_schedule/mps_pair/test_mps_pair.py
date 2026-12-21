#!/usr/bin/env python3
"""Check an isolated two-bin CABAC leaf with boundary vectors and the sealed Sony trace."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
from shutil import disk_usage
import subprocess
import sys


HERE = Path(__file__).resolve().parent
CABAC = HERE.parents[3] / "cabac"
TOP = "avc_cabac_mps_pair"
sys.path.insert(0, str(HERE.parent))
from profile_vcl4_mps_pairs import MpsPairTrace, VECTORS_SHA, replay, row


def serial_decision(arithmetic, width, offset, state, mps):
    lps_width = arithmetic["RANGE_COLUMNS"][64 * ((width >> 6) - 4) + state]
    mps_width = width - lps_width
    is_mps = offset < mps_width
    return (mps ^ (not is_mps), arithmetic["TRANSITIONS"][2 * state + is_mps],
            mps ^ (not is_mps and state == 0), mps_width if is_mps else lps_width,
            offset if is_mps else offset - mps_width)


def expected_pair(arithmetic, request, width, offset, first_state, first_mps, second_state, second_mps, same):
    fallback = (0,) * 10
    if not request or not (256 <= width <= 510 and offset < width):
        return fallback
    first = serial_decision(arithmetic, width, offset, first_state, first_mps)
    if first[0] != first_mps or first[3] < 256:
        return fallback
    state, mps = first[1:3] if same else (second_state, second_mps)
    second = serial_decision(arithmetic, first[3], first[4], state, mps)
    return (1, *first[:3], *second, int(second[3] < 256))


def directed_vectors(arithmetic, file):
    for width in (256, 257, 318, 319, 320, 321, 382, 383, 384, 385, 446, 447, 448, 449, 509, 510):
        for first_state in range(64):
            first = serial_decision(arithmetic, width, 0, first_state, 0)
            for second_state in (0, 1, 6, 31, 61, 62, 63):
                for same in (0, 1):
                    boundary = first[3]
                    offsets = {0, width - 1, boundary - 1, boundary}
                    if boundary >= 256:
                        state = first[1] if same else second_state
                        cutoff = serial_decision(arithmetic, boundary, 0, state, 0)[3]
                        offsets.update((cutoff - 1, cutoff, cutoff + 1))
                    for offset in sorted(offsets):
                        for first_mps in (0, 1):
                            # In same-context cases poison the old second MPS
                            # to exercise both fields of the forwarding path.
                            case = (1, width, offset, first_state, first_mps, second_state, first_mps ^ 1, same)
                            print(*case, *expected_pair(arithmetic, *case), file=file)
    for request, width, offset in ((0, 320, 0), (1, 0, 0), (1, 255, 0), (1, 511, 0), (1, 510, 510), (1, 510, 511)):
        case = (request, width, offset, 63, 1, 63, 1, 1)
        print(*case, *expected_pair(arithmetic, *case), file=file)


class CaptureTrace(MpsPairTrace):
    def __init__(self, arithmetic, stream):
        super().__init__(arithmetic)
        self.arithmetic = arithmetic
        self.stream = stream

    def verify_pair_arithmetic(self, second):
        super().verify_pair_arithmetic(second)
        first = self.previous_event
        same = self.previous_context == self.context
        state, mps = first[2:4] if same else second[2:4]
        case = (1, self.previous_input_interval, first[-2], first[2], first[3], state, mps, int(same))
        expected = expected_pair(self.arithmetic, *case)
        normalization = second[-1] - first[-1]
        row.require(expected == (1, first[4], first[6], first[7], second[4], second[6], second[7],
                                 second[-3] >> normalization, second[-2] >> normalization, int(normalization != 0)),
                    "isolated test vector differs from the live serial Sony trace")
        print(*case, *expected, file=self.stream)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("vectors", "ffmpeg_oracle_source", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    sony_issue = HERE.parent / "sony-au0-vcl4-issue-schedule.json"
    sony_profile = HERE.parent / "sony-au0-vcl4-mps-pairs.json"
    profile = json.loads(sony_profile.read_text())
    row.require(row.digest(args.vectors) == VECTORS_SHA and row.digest(sony_issue) == profile["issue_profile_sha256"],
                "Sony witness vector or issue profile identity differs")
    mem_kib = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    row.require(mem_kib >= 12 * 1024 ** 2 and disk_usage(args.output.parent).free >= 8 * 1024 ** 3 + 64 * 1024 ** 2,
                "the one-worker leaf build lacks its reserved memory or storage headroom")
    args.output.mkdir(mode=0o700)
    environment = run_path(str(CABAC.parents[2] / "tests/hevc-native-replay/replay.py"))
    verilator = environment["resolve_tool"](args.verilator)
    env = environment["verilator_environment"](verilator)
    sources = [HERE / f"{TOP}.sv", HERE / f"{TOP}_tb.cpp"]
    obj = args.output / "obj"
    with (args.output / "build.log").open("xb") as log:
        subprocess.run(["/usr/bin/time", "-v", "-o", args.output / "compiler.resources", verilator,
                        "--cc", "--exe", "--build", "--Wall", "-j", "1", "--top-module", TOP,
                        "--Mdir", obj, f"-I{CABAC}", *sources],
                       env=env, stdout=log, stderr=subprocess.STDOUT, timeout=100, check=True)
    print("Isolated leaf compiler linked", flush=True)

    directed = args.output / "directed.txt"
    with directed.open("x") as file:
        directed_vectors(run_path(str(row.REFERENCE)), file)
    sony = args.output / "sony-edges.txt"
    with sony.open("x") as file:
        serial = replay(args.vectors, args.ffmpeg_oracle_source, trace_factory=lambda ops: CaptureTrace(ops, file))
    adjacent = serial.pop("mps_map_adjacent_edges")
    disjoint = serial.pop("mps_map_disjoint_pairs")
    same_edges = sum(count for key, count in adjacent.items() if key[-1] == "same_context")
    row.require(json.loads(json.dumps(serial, sort_keys=True)) == json.loads(sony_issue.read_text())["arithmetic_trace"] and
                sum(adjacent.values()) == profile["adjacent_edges_and_pair_arithmetic_checks"] and
                sum(disjoint.values()) == profile["disjoint_pairs"], "Sony source trace differs from the measured schedule")
    output = subprocess.check_output([obj / f"V{TOP}", directed, sony], text=True, timeout=45)
    measurements = {}
    for line in output.splitlines():
        label, *values = line.split()
        measurements[label] = dict(zip(("cases", "accepted", "same_context", "needs_renorm"), map(int, values), strict=True))
    found = measurements["sony_au0_vcl4"]
    measured_directed = measurements["directed"]
    row.require(found["cases"] == found["accepted"] == sum(adjacent.values()) and found["same_context"] == same_edges and
                0 < measured_directed["accepted"] < measured_directed["cases"] and measured_directed["same_context"] and
                measured_directed["needs_renorm"], "leaf test missed required coverage")
    receipt = {"scope": "Isolated combinational CABAC two-regular-bin leaf simulation", "physical_hardware": False,
               "integrated_decoder": False, "compiled_clock_or_area": False,
               "sony_input_sha256": VECTORS_SHA, "sony_profile_sha256": row.digest(sony_profile),
               "sony_matched_macroblock_boundaries": serial["matched_macroblock_boundaries"],
               "sony_disjoint_eligible_pairs": sum(disjoint.values()), "counts": measurements,
               "sources_sha256": {path.name: row.digest(path) for path in
                                  (*sources, Path(__file__), CABAC / "avc_cabac_tables.svh", row.REFERENCE)},
               "generated_vectors_sha256": {path.name: row.digest(path) for path in (directed, sony)}}
    (args.output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(output, end="")


if __name__ == "__main__":
    main()
