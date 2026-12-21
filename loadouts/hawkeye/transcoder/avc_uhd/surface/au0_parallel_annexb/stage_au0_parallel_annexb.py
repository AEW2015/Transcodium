"""Stage and lint the opt-in AU0 ingress/descriptor adapter."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[1]
PINNED_SERIAL = AVC / "syntax/native_picture/chroma_first_level/sony-au0-first-level-live-annexb-stage.json"
PINNED_SERIAL_RESULT = PINNED_SERIAL.with_name("sony-au0-first-level-live-annexb.json")
PINNED_PARALLEL_RESULT = HERE.parent / "au0_parallel_picture/sony-au0-parallel-ping-pong-retained-grant.json"
TOP = "avc_uhd_au0_annexb_admission"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def replace_once(text, anchor, updated):
    if text.count(anchor) != 1:
        raise ValueError(f"expected precisely one source anchor {anchor!r}")
    return text.replace(anchor, updated)


def sources(serial_stage):
    seal = json.loads(PINNED_SERIAL.read_text())["source_sha256"]
    paths = (
        serial_stage / "ingress_tb.sv",
        serial_stage / "avc_header_prefix.sv",
        AVC / "ingress/avc_annexb_rbsp.sv",
        AVC / "syntax/native_picture/live_pps/avc_sony_live_pps.sv",
        AVC / "scaling/avc_pps_scaling_lists.sv",
    )
    result = {}
    for path in paths:
        data = path.read_bytes()
        if sha(data) != seal[path.name]:
            raise ValueError(f"serial stage source mismatch for {path}")
        result[path.name] = data
    marker = "    output logic slice_data_valid,"
    wrapper = result["ingress_tb.sv"].decode()
    result["ingress_tb.sv"] = replace_once(
        wrapper, marker, "    output logic headers_idle,\n" + marker
    ).encode()
    marker = "    output logic        slice_data_valid,"
    header = result["avc_header_prefix.sv"].decode()
    header = replace_once(header, marker, "    output logic        headers_idle,\n" + marker)
    marker = "    assign event_valid = !reset && phase == REPORT;"
    result["avc_header_prefix.sv"] = replace_once(
        header, marker, "    assign headers_idle = !reset && phase == WAIT_NAL;\n" + marker
    ).encode()
    result[f"{TOP}.sv"] = (HERE / f"{TOP}.sv").read_bytes()
    return result


def stage(serial_stage, work, verilator):
    source = sources(serial_stage)
    work.mkdir(parents=True, exist_ok=False)
    paths = []
    for name, data in source.items():
        path = work / name
        path.write_bytes(data)
        paths.append(path)
    command = [
        verilator, "--lint-only", "-Wall", "-Wno-UNUSEDPARAM", "-Wno-UNUSEDSIGNAL",
        "-Wno-PINCONNECTEMPTY",
        "--top-module", TOP, *map(str, paths),
    ]
    with (work / "lint.log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    receipt = {
        "schema": "hawkeye-sony-au0-parallel-annexb-admission-stage-v1",
        "scope": "parser/descriptor adapter lint; no physical or joined decoder evidence",
        "serial_stage_sha256": sha(PINNED_SERIAL.read_bytes()),
        "serial_live_result_sha256": sha(PINNED_SERIAL_RESULT.read_bytes()),
        "parallel_prepacketized_result_sha256": sha(PINNED_PARALLEL_RESULT.read_bytes()),
        "generated_source_sha256": {name: sha(data) for name, data in source.items()},
        "lint_passed": True,
    }
    (work / "stage.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial-stage", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    stage(args.serial_stage, args.work.resolve(), args.verilator)
