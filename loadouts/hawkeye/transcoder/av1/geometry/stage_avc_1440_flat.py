#!/usr/bin/env python3
"""Stage the persona 12 flat project and its exact six-picture JTAG bundle."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from replay_av1_1440 import FFMPEG, REPO, digest, edit
from replay_hevc_geometry import BUILD

sys.path.insert(0, str(REPO / "transcoder/shell"))
from prepare_codec_fit import PROJECT, stage_standalone_sources, standalone_sources

PERSONA = 12
AVC_FIXTURE = BUILD / "avc-pcm-1440p-r1/result.json"
HEVC_FLAT = REPO / "build/hawkeye-shell/hevc-av1-1440-flat-w4"
OLD_WRAPPER = "hawkeye_hevc_geometry_persona"
NEW_WRAPPER = "hawkeye_avc_geometry_persona"


def read_pinned(template, name, expected):
    source = template / name
    if digest(source) != expected:
        raise ValueError(f"The flat shell source changed: {source}")
    return source


def stage_shell(project, receipt, report):
    template = HEVC_FLAT
    template_manifest = template / "preparation.json"
    old = json.loads(template_manifest.read_text())
    qsf_name = f"{PROJECT}.qsf"
    qsf = "".join(line for line in (template / qsf_name).read_text().splitlines(keepends=True)
                  if not line.startswith("set_global_assignment -name LAST_QUARTUS_VERSION "))
    if sha256(qsf.encode()).hexdigest() != old["project_files"][qsf_name]:
        raise ValueError("The wide HEVC template source assignments changed")
    source_paths = standalone_sources(receipt, None)
    project.mkdir(parents=True)
    rtl, assets = stage_standalone_sources(project, receipt, "av1", source_paths)
    if not {"avc_pcm_nv12_packet.sv", "avc_intra_pcm_decode1080.sv", "hevc_geometry_persona_lane.sv"} <= {
        file.name for file in rtl
    }:
        raise ValueError("The verified AVC route lacks a required input or persona module")
    model_toplevel = next(Path(path) for path in report["sources"] if path.endswith("/prores_lane_sim.sv"))
    parameters = (".NATIVE_UHD(1'b0)", ".INPUT_AVC(1'b1)", ".AVC_OVERLAP_BANDS(1'b1)", ".READ_WINDOW(4)")
    model_source = model_toplevel.read_text()
    if (digest(model_toplevel) != report["sources"][str(model_toplevel)] or
            any(value not in model_source for value in parameters)):
        raise ValueError("The tested AVC persona parameters changed")

    top_name = f"{PROJECT}.sv"
    route_names = {path.name for path in rtl}
    sources = {str(path.relative_to(project)): digest(path) for path in (*rtl, *assets)}
    transfer = {}
    for name, expected in old["sources"].items():
        if name.startswith("route-rtl/") or name in {top_name, f"{OLD_WRAPPER}.sv"}:
            continue
        source = read_pinned(template, name, expected)
        if source.name in route_names:
            if digest(project / "route-rtl" / source.name) != expected:
                raise ValueError(f"Two incompatible copies of {source.name}")
            transfer[name] = None
            continue
        if Path(name).parts[0] == "..":
            target = os.path.relpath(source.resolve(), project)
        else:
            target = name
            path = project / target
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source.read_bytes())
        transfer[name] = target
        sources[target] = expected

    build_id = sha256(f"{digest(template_manifest)} {digest(receipt)} {PERSONA}".encode()).hexdigest()
    top = read_pinned(template, top_name, old["sources"][top_name]).read_text()
    top = edit(top, old["expected_base_id"], build_id)
    top = edit(top, "BOOT_PERSONA_ID(32'd10)", f"BOOT_PERSONA_ID(32'd{PERSONA})")
    top = edit(top, OLD_WRAPPER, NEW_WRAPPER)
    (project / top_name).write_text(top)
    wrapper_name = f"{NEW_WRAPPER}.sv"
    wrapper_path = project / wrapper_name
    wrapper = read_pinned(template, f"{OLD_WRAPPER}.sv", old["sources"][f"{OLD_WRAPPER}.sv"]).read_text()
    wrapper = edit(wrapper, OLD_WRAPPER, NEW_WRAPPER)
    wrapper = edit(wrapper, "identity_persona_id <= persona_reset ? 32'd0 : 32'd10;",
                   f"identity_persona_id <= persona_reset ? 32'd0 : 32'd{PERSONA};")
    wrapper = edit(wrapper, ".NATIVE_UHD(1'b0), .READ_WINDOW(4)",
                   ".NATIVE_UHD(1'b0), .INPUT_AVC(1'b1), .AVC_OVERLAP_BANDS(1'b1), .READ_WINDOW(4)")
    wrapper_path.write_text(wrapper)
    for name in (top_name, wrapper_name):
        sources[name] = digest(project / name)

    assignments = []
    route_entries = []
    for path in rtl:
        kind = "SYSTEMVERILOG_FILE" if path.suffix == ".sv" else "VERILOG_FILE"
        route_entries.append(f'set_global_assignment -name {kind} "{path.relative_to(project)}"')
    for line in qsf.splitlines():
        file_assignment = re.fullmatch(r'set_global_assignment -name (\w+_FILE) "([^"]+)"', line)
        if file_assignment:
            item = file_assignment[2]
            if item.startswith("route-rtl/"):
                continue
            if item == f"{OLD_WRAPPER}.sv":
                assignments.extend(route_entries)
                assignments.append(f'set_global_assignment -name SYSTEMVERILOG_FILE "{wrapper_name}"')
                continue
            if item in transfer:
                target = transfer[item]
                if target is None:
                    continue
                line = f'set_global_assignment -name {file_assignment[1]} "{target}"'
        assignments.append(line)
    (project / qsf_name).write_text("\n".join(assignments) + "\n")
    for name, expected in old["project_files"].items():
        if name != qsf_name:
            (project / name).write_bytes(read_pinned(template, name, expected).read_bytes())

    for name in sources:
        if digest(project / name) != sources[name]:
            raise ValueError(f"Source-only registration changed: {name}")
    registered = re.findall(r'^set_global_assignment -name (?:SYSTEMVERILOG|VERILOG)_FILE "([^"]+)"$',
                            (project / qsf_name).read_text(), re.M)
    if len(registered) != len({Path(name).name for name in registered}) or not len(route_entries):
        raise ValueError("Ambiguous codec source registration")
    for name in registered:
        if not (project / name).is_file():
            raise ValueError(f"The project references a missing source: {name}")

    tool = Path(report["build"][0])
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    package = next(project / name for name in sources if Path(name).name == "hawkeye_frame_pkg.sv")
    lint = [str(tool), "--lint-only", "--assert", "--timescale-override", "1ns/1ps", "--top-module", NEW_WRAPPER,
            "--Mdir", str(project / "lint-obj"), "-Iroute-rtl", str(package), *map(str, rtl), str(wrapper_path)]
    with (project / "route-lint.log").open("w") as log:
        subprocess.run(lint, cwd=project, env=env, check=True, stdout=log, stderr=subprocess.STDOUT)
    return {**old, "boot_persona_id": PERSONA, "input_codec": "avc", "output_size": [2560, 1440],
            "expected_base_id": build_id, "route_replay_receipt_sha256": digest(receipt),
            "template_preparation_sha256": digest(template_manifest), "sources": sources,
            "codec_lint_command": lint, "input_bytes_max": 0x800000, "output_bytes_max": 0x10000,
            "output_offset": 0xb40000, "raw_surface_offset": 0x01001000,
            "project_files": {name: digest(project / name) for name in old["project_files"]}}


def stage_bundle(bundle, receipt, report):
    _, cases, oracle, capture = map(Path, report["replay"])
    if digest(capture) != digest(oracle) or digest(capture) != report["capture_sha256"]:
        raise ValueError("The joined capture or its AV1 oracle changed")
    video = capture.read_bytes()
    rows = [line.split() for line in cases.read_text().splitlines()]
    if len(rows) != 6 or len(report["frames"]) != 6:
        raise ValueError("Expected the six qualified native AVC access units")
    headers = subprocess.run([str(FFMPEG), "-nostdin", "-hide_banner", "-loglevel", "info", "-f", "obu",
                              "-i", str(capture), "-c:v", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"],
                             check=True, capture_output=True, text=True).stderr
    av1_types = [int(kind) for kind in re.findall(r"\bframe_type\s+[01]+\s+=\s+(\d+)", headers)]
    if len(av1_types) != len(rows) or any(kind not in (0, 1) for kind in av1_types) or [
        kind == 0 for kind in av1_types
    ] != [bool(frame["keyframe"]) for frame in report["frames"]]:
        raise ValueError("Independent AV1 header inspection disagrees with completion flags")
    fixture = json.loads(AVC_FIXTURE.read_text())
    input_file = Path(rows[0][1])
    if digest(input_file) != fixture["elementary_sha256"]:
        raise ValueError("The qualified AVC source changed")
    bundle.mkdir(parents=True)
    frames = []
    position = 0
    with input_file.open("rb") as compressed:
        for sequence, (row, result) in enumerate(zip(rows, report["frames"], strict=True)):
            label, source, offset, size, _, _, encoded_size = row
            offset, size, encoded_size = map(int, (offset, size, encoded_size))
            if Path(source) != input_file or size != fixture["frames"][sequence]["bytes"]:
                raise ValueError(f"Invalid source packet description: {label}")
            compressed.seek(offset)
            packet = compressed.read(size)
            vcl = [packet[match.end()] & 31 for match in re.finditer(rb"\x00\x00\x00?\x01", packet)
                   if match.end() < len(packet) and 0 < (packet[match.end()] & 31) <= 5]
            if vcl != [5] or len(packet) != size or not 0 < size <= 0x800000:
                raise ValueError(f"Expected one complete 1440p AVC IDR: {label}")
            expected = video[position:position + encoded_size]
            if len(expected) != encoded_size or encoded_size != result["bytes"] or not 0 < encoded_size <= 65536:
                raise ValueError(f"Unexpected AV1 packet size: {label}")
            (bundle / f"input-{sequence}.h264").write_bytes(packet)
            (bundle / f"expected-{sequence}.obu").write_bytes(expected)
            frames.append({"pts": sequence * 3000, "random_access": True, "input_idr": True,
                           "keyframe": bool(result["keyframe"]), "input_bytes": size,
                           "input_sha256": sha256(packet).hexdigest(), "output_bytes": encoded_size,
                           "output_sha256": sha256(expected).hexdigest()})
            position += encoded_size
    if position != len(video):
        raise ValueError("AV1 oracle bytes remain after the last expected packet")
    return {"schema": 1, "persona_id": PERSONA, "time_base": "1/90000", "output_size": [2560, 1440],
            "frames": frames, "distinct_source_pictures": len({int(row[5]) for row in rows}),
            "capture_sha256": digest(capture), "i420_sha256": report["decoders"],
            "rtl_oracle_receipt_sha256": digest(receipt), "fixture_cases_sha256": digest(cases)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("project", type=Path)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    receipt, project, bundle = (path.resolve() for path in (args.receipt, args.project, args.bundle))
    report = json.loads(receipt.read_text())
    if not (report["input_codec"] == "avc" and report["geometry"] == "1440p" and report["avc_overlap_bands"] and
            report["surface_read_window"] == 4 and report["band_memory"]["lanes"] == 32):
        raise ValueError("Expected the banked native 1440p AVC replay")
    preparation = stage_shell(project, receipt, report)
    manifest = stage_bundle(bundle, receipt, report)
    (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    preparation["jtag_fixture_manifest_sha256"] = digest(bundle / "manifest.json")
    (project / "preparation.json").write_text(json.dumps(preparation, indent=2) + "\n")
    print(project / f"{PROJECT}.qpf", flush=True)
    print(bundle / "manifest.json", flush=True)


if __name__ == "__main__":
    main()
