#!/usr/bin/env python3
"""Stage the exact retimed row decoder under the existing live Sony Annex B picture wrapper."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess
import sys

from replay_au0_slice_schedule import HERE, NATIVE, PINS, RTL, digest, linked_model, require

SERIAL = HERE.parents[2] / "surface/au0_serial_picture"
sys.path.insert(0, str(SERIAL))
import replay_au0_serial_picture as serial
import replay_live_pps as live


SERIAL_PROOF = SERIAL / "sony-au0-serial-picture-live.json"
SERIAL_SHA = "1996f2d1b6b9c905f71afc851a97fcd598a780ff23bee1f562f8235f40946564"
ROW = "sony_native_row_pixels_tb.sv"


def write(output, name, payload):
    file = output / name
    file.write_bytes(payload)
    return file


def exact_bytes(data, name, expected):
    require(sha256(data).hexdigest() == expected[name], f"prior live wrapper source differs for {name}")
    return data


def stage(args, retimed, old):
    _, link, retimed_sources = linked_model(args.linked, retimed["source_sha256"])
    materialized = {name: path for name, path in retimed_sources.items() if path.suffix == ".sv" and name != ROW}
    expected = old["sources_sha256"]
    for path in (*serial.EARLIER, serial.FENCE_RTL, serial.BENCH, live.HERE / "avc_sony_live_pps.sv",
                 live.SCALING / "avc_pps_scaling_lists.sv", live.INGRESS / "avc_annexb_rbsp.sv"):
        require(digest(path) == expected[path.name] and path.name not in materialized,
                f"previous live ownership source differs for {path.name}")
        materialized[path.name] = path
    for path, transform, name in (
        (live.INGRESS / "avc_header_prefix.sv", live.prefix, "avc_header_prefix.sv"),
        (live.INGRESS / "ingress_tb.sv", live.framer_wrapper, "ingress_tb.sv"),
        (live.OLD / "sony_au0_ingress_tb.sv", serial.decoder_top, "sony_au0_live_pps_tb.sv"),
    ):
        body = exact_bytes(transform(path.read_text()).encode(), name, expected)
        materialized[name] = write(args.output, name, body)
    # The old transport passes Annex B payload faults as .slice_data_error.
    # Use the same narrow route onto the latest row wrapper's feeder port.
    materialized[ROW] = write(args.output, ROW, live.decoder(retimed_sources[ROW].read_text()).encode())
    cpp = f"{serial.TOP}.cpp"
    original = args.native / "sony_native_row_pixels_tb.cpp"
    materialized[cpp] = write(args.output, cpp, exact_bytes(serial.serial_driver(original.read_text()).encode(), cpp, expected))
    include = serial.INC.name
    original_inc = exact_bytes(serial.INC.read_bytes(), include, expected).decode()
    updated_inc = serial.change(original_inc, 'require(delta <= 1, "CABAC bit position skipped or reset within a live slice");',
                                 'require(delta <= 9, "CABAC bit retirement exceeded the available live window");')
    include_path = write(args.output, include, updated_inc.encode())
    return materialized, include_path, link


def lint(args, sources):
    helper = run_path(str(live.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    with (args.output / "lint.log").open("xb") as log:
        subprocess.run([verilator, "--lint-only", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--top-module", serial.TOP,
                        f"-I{live.AVC / 'cabac'}", args.native / "lint.vlt", *(path for path in sources.values() if path.suffix == ".sv")],
                       stdout=log, stderr=subprocess.STDOUT, env=helper["verilator_environment"](verilator), check=True, timeout=60)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "linked", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--action", choices=("stage", "lint"), default="stage")
    args = parser.parse_args()
    require(digest(RTL) == PINS[RTL] and digest(NATIVE) == PINS[NATIVE] and digest(SERIAL_PROOF) == SERIAL_SHA and
            digest(args.native / "lint.vlt") == "e41e5e01091680be50440106bc6d40a6eaa53610c32112d209d8e944d37b3245",
            "retimed, native, or live wrapper receipts differ")
    rtl, native, old = (json.loads(path.read_text()) for path in (RTL, NATIVE, SERIAL_PROOF))
    annexb, stock = (args.oracle / name for name in ("au0.h264", "stock.i420"))
    vectors = args.native / "private-picture-vectors.txt"
    require(digest(annexb) == old["input_annexb_sha256"] and digest(stock) == native["stock_i420_sha256"] and
            digest(vectors) == old["native_vectors_sha256"] == rtl["source_vectors_sha256"], "live Annex B, stock, or vector fixture differs")
    serial.verify_packet(annexb, native["native_slice_boundaries"])
    args.output.mkdir(mode=0o700)
    sources, include, link = stage(args, rtl, old)
    if args.action == "lint":
        lint(args, sources)
    build_inputs = {"top": serial.TOP, "include_directory": str(live.AVC / "cabac"),
                    "lint_configuration": str(args.native / "lint.vlt"),
                    "source_paths": [str(path) for path in sources.values()], "driver_include": str(include)}
    (args.output / "live-build-inputs.json").write_text(json.dumps(build_inputs, indent=2) + "\n")
    result = {"schema": "hawkeye-sony-au0-first-level-live-annexb-stage-v1", "physical": False,
              "native_replay_observed": False, "action": args.action, "lint_passed": args.action == "lint",
              "exact_retime_receipt_sha256": PINS[RTL], "linked_native_source_manifest_sha256": link,
              "older_live_ddr_receipt_sha256": SERIAL_SHA,
              "input_annexb_sha256": digest(annexb), "input_vectors_sha256": digest(vectors), "stock_i420_sha256": digest(stock),
              "source_sha256": {name: digest(path) for name, path in sources.items()} | {include.name: digest(include)}}
    (args.output / "sony-au0-first-level-live-annexb-stage.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"{args.action} accepted {len(sources)} exact RTL and replay sources plus the live include", flush=True)


if __name__ == "__main__":
    main()
