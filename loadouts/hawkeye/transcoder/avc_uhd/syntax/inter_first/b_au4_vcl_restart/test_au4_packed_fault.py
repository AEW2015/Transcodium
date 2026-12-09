#!/usr/bin/env python3
"""Exercise the proven aligned-reference fault and exact retry on original AU4 motion."""

from argparse import ArgumentParser
import json
from pathlib import Path
import runpy
import subprocess

from replay_au4_packed_reference import AVC, HERE, PACKED_PROOF, PACKED_RTL, SOURCE_NAME, digest, require


DETAIL = "private-au4-second-vcl-details.json"
QP = HERE.parent / "qpel"


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "donor", "au0", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    source, donor = (json.loads(path.read_text()) for path in (HERE / SOURCE_NAME, QP / PACKED_PROOF))
    required = {args.oracle / SOURCE_NAME: digest(HERE / SOURCE_NAME), args.donor / PACKED_PROOF: digest(QP / PACKED_PROOF),
                args.oracle / DETAIL: source["original_source_trace_details_sha256"], args.au0: donor["original_reference_sha256"],
                **{args.donor / name: donor["source_sha256"][name] for name in PACKED_RTL},
                **{QP / name: donor["source_sha256"][name] for name in ("p_packed_prediction_tb.cpp", "p_group_fixture.hpp")}}
    require(all(digest(path) == expected for path, expected in required.items()), "pinned stock inputs or predictor source differs")
    args.output.mkdir(mode=0o700)
    observed = json.loads((args.oracle / DETAIL).read_text())
    cases = args.output / "private-au4-directed-groups.txt"
    with cases.open("x") as output:
        # The existing directed harness injects the failed return in its second case.
        for mb in (3841, 3840):
            item = observed[str(mb)]
            require(item["NEXT_MB"][0][3:7] == [1, 0, 0, 0], f"unexpected partition at original MB{mb}")
            motion = {(list_id, index, x, y) for list_id, _, index, _, x, y in item["NEXT_GRID"]}
            l0, entry, mx, my = next(iter(motion))
            require(len(motion) == 1 and (l0, entry) == (0, 0), f"unexpected original reference at MB{mb}")
            pixels = "".join(data for _, data in sorted(item["PRED"]))
            require(len(pixels) == 768, "incomplete stock macroblock prediction")
            print(mb % 240 * 16, mb // 240 * 16, 0, 7, mx, my, 0, 0, 0, 0, 0, 0, pixels, file=output)
    helper = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    top = "avc_uhd_inter_p_packed_predict"
    obj = args.output / "obj"
    with (args.output / "build.log").open("xb") as log:
        subprocess.run([tool, "--cc", "--exe", "--build", "--Wall", "-j", "1", "--Mdir", obj, "--top-module", top,
                        "-GSELECTIVE_TAPS=1'b1", "-GMAX_OUTSTANDING=4", *(args.donor / name for name in PACKED_RTL),
                        QP / "p_packed_prediction_tb.cpp"], stdout=log, stderr=subprocess.STDOUT,
                       env=helper["verilator_environment"](tool), check=True, timeout=180)
    output = subprocess.check_output([obj / f"V{top}", args.au0, cases], text=True, timeout=60)
    rows = {label: list(map(int, values)) for line in output.splitlines() for label, *values in (line.split(),)}
    require(list(rows) == ["A", "B", "F", "R", "I"] and rows["A"][0] == rows["B"][0] == 192 and
            rows["F"][0] == 1 and rows["F"][-1] == 4 and rows["R"][0] == rows["I"][0] == 96,
            "ordered fault drain, stock retry or invalidation coverage was missed")
    labels = ("groups", "cycles", "luma_beats", "cb_beats", "cr_beats", "peak_outstanding")
    result = {"scope": "Exact AU4 stock predictions, stalled address tags and four-credit read fault recovery",
              "physical": False, "native_au": 4, "macroblocks_in_fixture_order": [3841, 3840], "fault_macroblock": 3840,
              "reference_sha256": digest(args.au0), "vectors_sha256": digest(cases), "packed_donor_sha256": digest(QP / PACKED_PROOF),
              "source_details_sha256": source["original_source_trace_details_sha256"],
              "observations": {key: dict(zip(labels, row, strict=True)) for key, row in rows.items()}}
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output.rstrip())


if __name__ == "__main__":
    main()
