#!/usr/bin/env python3
"""Replay the 24-picture native P8 or P9 PCM model."""
from argparse import ArgumentParser
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys

HERE = Path(__file__).resolve().parent
COMMON = HERE.with_name("hevc-native-replay")
RECIPES = HERE.parents[1] / "quartus"
BASES = {
    "avc": (8, "90f5424e9dee64f364fb54e2a73f854f2cda682ff72408bb04080912c2f2b616", "h264",
            "6dc20f7880d3d8d44b8c34f4dd4579c6e11a51869ccb46780d13f9d1ab4a6ba7"),
    "hevc": (9, "eeea3ba29dd2217efc678270c080ac836bf4874ea521006a6fd1deb211f8ff65", "hevc",
             "4d7f58560dfd6609d5186d5fa01805790e0befa5768cdbdf89a783688edb13ef"),
}
COMMON_PINS = {"ip_model.sv": "49860dc3b3665b8df3b386932856bb71aa65c7d692e03b84a6b0fc61b38285c6",
               "arria10_pr_avmm_bfm.sv": "5a8e2cc16b4d28e0cddbd5ee04dc74cd7a98c60e386ab6d9af61faff3d8b786c"}
ROW_PIN = "d15583d00eea28ced947a954f78e5ee64673c55665fe7f20459a9d72e4d6a958"
P8_VARIANTS = {
    "verify-response": ("921bc26a6e6922ca9376fec07b70ab7474cfa5a02893db31edd4ea1ec6794105",
                        "de6807a2604215c18fcf59b41f53997f48601abbb2a57040647972cdddb02aec"),
    "band-base-c2h-validation": ("ddf1beb61c80b0f250be6f7f572075a291bac81193b92d28ab3e0dd5ded9e74d",
                                  "de6807a2604215c18fcf59b41f53997f48601abbb2a57040647972cdddb02aec"),
    "ar-lookahead": ("5958dbe6146ec669f5b2a9718add54c86b26a0de80b6f537a960dfc6e002104e",
                     "17c863caef6366a00c5e2de2ca5c6b9675ac5c56181b45a16a3eb5f33ad5a432"),
    "explicit-m20k": ("bfb8ea204cff1c1493be81f1c1f5ba5e174f87579f1e62b999327449587d8eeb",
                        "4eb8290dea7f308a2564ffb5c006e02132688be48f4d5b48694886044ab4bc29"),
    "row-memory": ("096654c473297f242bdb03c88016176c82369d3ca3401ddac4c6bff2f7085189",
                   "c5c6eb04ffe723d48bcee6fa3f79dabd131ba20877c6799c151acb29018fa0de"),
    "octet-read": ("75170877ada9f1ab5ba5c1c2dc5662a381e3f0488bd430dd10b95a7c40244d33",
                   "dec43f22ec4a2b552be8fb08ab9b6c98e07b5eae9f009a66122ab7ce40a9e1f0"),
}
P9_VARIANTS = {
    "ar-lookahead": ("6089b0d2eba4a6d04b4fcfd8830e2847a633c0acabdf312e58d7551f0ebdfbe5",
                     "17c863caef6366a00c5e2de2ca5c6b9675ac5c56181b45a16a3eb5f33ad5a432"),
    "octet-read": ("60a0061168f41f74764e24192eda586058c2f4470d809ae389e0076968b4d5cb",
                   "dec43f22ec4a2b552be8fb08ab9b6c98e07b5eae9f009a66122ab7ce40a9e1f0"),
}
BANK_B_VARIANTS = {"octet-read", "explicit-m20k", "ar-lookahead", "band-base-c2h-validation", "verify-response"}
BANK_B_PROBE_PIN = "4d37f0014d7e2283ad10279e136c7fe8ed3e0889d1f726a7ae41e8593e7e0ce7"
BANK_B_MARKER = "NATIVE_P{persona}_INACTIVE_BANK_PASS pio_read=1 pio_write=1 h2c=7 c2h=7"
I420_SHA = "de543fc514c039e090542f15bb4b45b41aeddeb3ef6f9924c0e2aabdb9da84e0"
COUNT = 24
RATE = 32
ASSIGNMENTS = {"SYSTEMVERILOG_FILE", "VERILOG_FILE", "SEARCH_PATH", "VERILOG_MACRO", "QIP_FILE", "SDC_FILE"}
DATASETS = {"avc": "84d22503b53c1fcba46c5327e5f29773c8e9de60a483593ef326db73367c5563",
            "hevc": "8923f29a9d30508ad50d0045daa404b891358101701f8b25d46910acf0f7cfbe"}


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


helper = load_module("hawkeye_hevc_replay_common", COMMON / "replay.py")
require, checked, digest = helper.require, helper.checked, helper.digest


def relevant_assignments(text):
    for line in text.splitlines():
        tokens = shlex.split(line, comments=True)
        if len(tokens) >= 4 and tokens[:2] == ["set_global_assignment", "-name"] and tokens[2] in ASSIGNMENTS:
            yield tuple(tokens[2:4])


def identity(route, variant):
    if variant == "row-register":
        return BASES[route][1], ROW_PIN
    variants = P8_VARIANTS if route == "avc" else P9_VARIANTS
    require(variant in variants, f"{variant} is unavailable for {route} output")
    return variants[variant]


def check_project(project, recipes, route, variant="row-register"):
    persona = BASES[route][0]
    base, reader_pin = identity(route, variant)
    prepare = load_module("hawkeye_pcm_row_prepare", recipes / "prepare.py")
    profile = f"hevc-{route}-1080p-native-duplex-{variant}"
    manifest_file = recipes / profile / "manifest.json"
    manifest = json.loads(manifest_file.read_bytes())
    require(manifest["base_id"] == base and manifest["boot_persona_id"] == persona,
            "project is not the exact selected native recipe")
    common = json.loads((recipes / prepare.RECIPE.name / "manifest.json").read_bytes())
    sources = prepare.checked_sources(recipes / profile, manifest, common)
    top = manifest["project"]
    template = f"{top}.qsf.in"
    for name, pin in manifest["source_files"].items():
        if name != template:
            checked(project / name, pin)
    checked(project / "codec-rtl/hevc_uhd_cu_reader_pack4.sv", reader_pin)
    require(base in (project / f"{top}.sv").read_text(), "literal top base does not match recipe")
    ref = list(relevant_assignments(sources[template].read_text()))
    actual = list(relevant_assignments((project / f"{top}.qsf").read_text()))
    require(len(ref) == len(actual), "QSF assignments differ")
    arguments = []
    for (kind, value), (next_kind, next_value) in zip(ref, actual, strict=True):
        require(kind == next_kind, "QSF assignment order differs")
        if value.startswith("@") and value.endswith("@"):
            checked(project / next_value, manifest["external_assets"][value[1:-1]]["sha256"])
        else:
            require(value == next_value, f"QSF assignment differs for {value}")
        if kind == "VERILOG_MACRO":
            arguments.append("-D" + next_value)
        elif kind == "SEARCH_PATH":
            arguments.append("-I" + str((project / next_value).resolve(strict=True)))
        elif kind in {"SYSTEMVERILOG_FILE", "VERILOG_FILE"}:
            arguments.append(str((project / next_value).resolve(strict=True)))
    return arguments, digest(manifest_file)


def fixture(route, oracles):
    _, _, extension, fixture_pin = BASES[route]
    pins = json.loads(checked(HERE / "fixture" / f"{route}.json", fixture_pin).read_bytes())["frames"]
    require(len(pins) == COUNT and len({row["raw_crc"] for row in pins}) == 8, "fixture does not have eight distinct pictures")
    for index, row in enumerate(pins):
        require(row["sequence"] == index and row["input_random_access"] == (index % 3 == 0)
                and row["expected_output_idr"], "fixture sequence or random access changed")
        input_path = checked(COMMON / "fixture/1080p" / f"frame-{index}.hevc", row["input_sha256"])
        oracle_path = checked(oracles / f"output-{index}.{extension}", row["output_sha256"])
        require(input_path.stat().st_size == row["input_bytes"] and oracle_path.stat().st_size == row["output_bytes"],
                "fixture extent differs")
    return pins


def explicit_ram_model(variant):
    if variant in {"explicit-m20k", "ar-lookahead", "band-base-c2h-validation", "verify-response"}:
        return [checked(HERE / "rtl/altsyncram_row_model.sv",
                        "bc63fa5b9b114b6b28dff9ba1f64e675fddf23d24d758216d0ae09b0e11460e6")]
    return []


def prepare_model(output, route, oracles, rows, variant="row-register"):
    persona, _, extension, _ = BASES[route]
    output.mkdir(parents=True)
    staged = output / "fixture"
    staged.mkdir()
    for index in range(COUNT):
        input_name, output_name = f"frame-{index}.hevc", f"output-{index}.{extension}"
        (staged / input_name).symlink_to(COMMON / "fixture/1080p" / input_name)
        (staged / output_name).symlink_to(oracles / output_name)
    header = []
    for field in ("input_bytes", "output_bytes"):
        sizes = ", ".join(str(row[field]) for row in rows)
        header.append(f"localparam int {field} [{COUNT}] = '{{{sizes}}};")
    (output / "fixed_hevc_fixture.svh").write_text("\n".join(header) + "\n")
    source = checked(HERE / "rtl/board_tb.sv", "9cc7f06ff7e3bfe2e04aa7c3a5e21147bc7759f4a12500ef5549895a700ff2f1").read_text()
    if route == "hevc":
        edits = {"%s/output-%0d.h264": "%s/output-%0d.hevc",
                 'if (value != 8) $fatal(1, "fit did not expose PCM persona 8");':
                 'if (value != 9) $fatal(1, "fit did not expose PCM persona 9");',
                 "HEVC_DUPLEX_IDENTIFIED persona=8": "HEVC_DUPLEX_IDENTIFIED persona=9"}
        for old, new in edits.items():
            require(source.count(old) == 1, "fixed board harness text differs")
            source = source.replace(old, new)
    require(f"HEVC_DUPLEX_IDENTIFIED persona={persona}" in source, "fixture persona differs from model")
    if variant in BANK_B_VARIANTS:
        probe = checked(HERE / "rtl/bank_b_probe.svh", BANK_B_PROBE_PIN).read_text()
        anchor = "        posts_before = payload_posts;\n        reads_before = read_requests;\n"
        marker = BANK_B_MARKER.format(persona=8)
        require(source.count(anchor) == 1 and probe.count(marker) == 1, "fixed native probe anchor differs")
        probe = probe.replace(marker, BANK_B_MARKER.format(persona=persona))
        source = source.replace(anchor, probe + "\n" + anchor)
    (output / "board_tb.sv").write_text(source)
    return staged


def score(transcript, capture, rows, route, ffmpeg, dec265, ldecod=None, variant="row-register"):
    text = transcript.read_text()
    persona, _, extension, fixture_pin = BASES[route]
    base, _ = identity(route, variant)
    if variant in BANK_B_VARIANTS:
        helper.one_match(rf"^{BANK_B_MARKER.format(persona=persona)}$", text)
    helper.one_match(rf"^HEVC_DUPLEX_IDENTIFIED persona={persona} ns=\d+$", text)
    helper.one_match(r"^HAWKEYE_HEVC_NATIVE_DUPLEX_EXACT frames=24 read_tlps=\d+ payload_posts=\d+ transactions=\d+$", text)
    overlap = helper.one_match(r"^PCM_NATIVE_OVERLAP (.+)$", text)
    with capture.open("rb") as stream:
        for row in rows:
            require(sha256(stream.read(row["output_bytes"])).hexdigest() == row["output_sha256"],
                    f"encoded output differs at sequence {row['sequence']}")
        require(not stream.read(1), "capture contains extra output")
    require(digest(capture) == DATASETS[route], "complete encoded capture hash differs")
    origin = int(helper.one_match(r"^HEVC_DUPLEX_RELEASE_START ns=(\d+)$", text))
    releases = [origin + index * 1_000_000_000 // RATE for index in range(COUNT)]
    events = {}
    for name in ("UPLOADED", "SUBMITTED", "ISSUED", "PCM_START", "CODEC_FENCE", "FENCED", "C2H_START", "NATIVE_EXACT", "RELEASED"):
        observed = [tuple(map(int, values)) for values in re.findall(
            rf"^HEVC_DUPLEX_{name} sequence=(\d+) bytes=(\d+) ns=(\d+)$", text, re.M)]
        require([index for index, _, _ in observed] == list(range(COUNT)), f"{name} sequence missing or out of order")
        events[name] = [time for _, _, time in observed]
    for stamps in zip(releases, *events.values(), strict=True):
        require(list(stamps) == sorted(stamps), "native frame crossed a pre-upload, issue or output fence boundary")
    exact = events["NATIVE_EXACT"]
    phase_max = lambda start, end: max(b - a for a, b in zip(start, end, strict=True))
    fps = (COUNT - 1) * 1_000_000_000 / (exact[-1] - exact[0])
    worst = phase_max(releases, exact)
    backlog = max(index + 1 - sum(ack <= due for ack in exact) for index, due in enumerate(releases))
    misses = sum(ack - due > 50_000_000 for due, ack in zip(releases, exact, strict=True))
    stock = {}
    ffmpeg = helper.resolve_tool(ffmpeg)
    checksum = subprocess.check_output([str(ffmpeg), "-nostdin", "-v", "error", "-xerror", "-f", extension,
                                        "-i", str(capture), "-pix_fmt", "yuv420p", "-c:v", "rawvideo", "-f", "hash", "-"],
                                       text=True).strip()
    require(checksum == "SHA256=" + I420_SHA, "FFmpeg decoded I420 differs")
    stock["ffmpeg"] = I420_SHA
    if route == "hevc":
        output = capture.with_name("libde265.i420")
        tool = helper.resolve_tool(dec265)
        helper.run_logged([str(tool), "-q", "-t", "1", "-o", str(output), str(capture)], capture.parent,
                          capture.with_name("libde265.log"))
        checked(output, I420_SHA)
        stock["libde265"] = I420_SHA
    elif ldecod is not None:
        audit = load_module("hawkeye_pcm_audit", HERE.parent / "audit_pcm_annexb.py")
        executable = helper.resolve_tool(str(ldecod))
        audit.verify_jm(executable, capture.resolve(), COUNT * 1920 * 1080 * 3 // 2, I420_SHA)
        stock["jm"] = I420_SHA
    return {"scope": "whole board native PCIe and DDR RTL model", "base_id": base, "persona_id": persona,
            "pictures": COUNT, "distinct_decoded_pictures": 8, "scheduled_hz": RATE, "modeled_clock_mhz": [125, 200, 250],
            "fixture_manifest_sha256": fixture_pin, "capture_sha256": DATASETS[route], "trace_sha256": digest(transcript),
            "first_to_last_dma_cadence_fps": fps, "maximum_release_to_ack_ns": worst,
            "maximum_codec_issue_to_fence_ns": phase_max(events["ISSUED"], events["CODEC_FENCE"]),
            "maximum_codec_decode_ns": phase_max(events["ISSUED"], events["PCM_START"]),
            "maximum_pcm_encode_fence_ns": phase_max(events["PCM_START"], events["CODEC_FENCE"]),
            "maximum_c2h_fetch_ack_ns": phase_max(events["C2H_START"], exact), "maximum_waiting_at_release": backlog,
            "misses_50ms": misses, "modeled_pace_pass": fps > 30 and misses == 0 and backlog <= 2,
            "old_lease_overlap": overlap, "stock_i420_sha256": stock,
            "inactive_bank_rejection_checked": variant in BANK_B_VARIANTS,
            "absolute_time_ns": events | {"RELEASE": releases}}


def compare_control(control, current):
    for field in ("capture_sha256", "pictures", "fixture_manifest_sha256", "modeled_clock_mhz", "scheduled_hz"):
        require(control[field] == current[field], f"control replay differs in {field}")
    before, after = control["absolute_time_ns"], current["absolute_time_ns"]
    require(before.keys() == after.keys(), "control phase boundaries differ")
    release_shift = [now - old for old, now in zip(before["RELEASE"], after["RELEASE"], strict=True)]
    deltas = {}
    for phase, times in after.items():
        absolute = [now - old for old, now in zip(before[phase], times, strict=True)]
        require(len(absolute) == COUNT, "control phase count differs")
        relative = [delta - shift for delta, shift in zip(absolute, release_shift, strict=True)]
        deltas[phase] = {"absolute_delta_ns": absolute, "release_relative_delta_ns": relative}
    return {"control_base_id": control["base_id"], "all_phases": deltas}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=BASES)
    parser.add_argument("project", type=Path, help="prepared Quartus project")
    parser.add_argument("oracles", type=Path, help="directory of the 24 pinned output-N.h264 or output-N.hevc files")
    parser.add_argument("output", type=Path, help="fresh test output directory")
    parser.add_argument("--recipes", type=Path, default=RECIPES)
    parser.add_argument("--variant", choices=("row-register", *P8_VARIANTS), default="row-register")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--dec265", default="dec265")
    parser.add_argument("--ldecod", type=Path, help="JM reference decoder for the AVC output with adjacent decoder.cfg")
    parser.add_argument("--compare-control", type=Path, help="prior portable replay receipt for the same fixture")
    parser.add_argument("--verify-only", action="store_true", help="check profile and fixture inputs, and stage the model")
    args = parser.parse_args()
    try:
        require(args.jobs > 0, "--jobs must be positive")
        require(args.ldecod is None or args.route == "avc", "--ldecod requires the AVC output route")
        project, out, oracles, recipes = [path.resolve() for path in (args.project, args.output, args.oracles, args.recipes)]
        sources, recipe_pin = check_project(project, recipes, args.route, args.variant)
        rows = fixture(args.route, oracles)
        ram_models = explicit_ram_model(args.variant)
        staged = prepare_model(out, args.route, oracles, rows, args.variant)
        if args.verify_only:
            print(out / "board_tb.sv")
            return
        tool = helper.resolve_tool(args.verilator)
        obj = out / "obj"
        other = [checked(COMMON / "rtl" / name, pin) for name, pin in COMMON_PINS.items()]
        memory = checked(HERE / "rtl/memory.sv", "4c1fad013e0883f77385c87f07c8e4f57eb1bd6931a619e08b2ff2c9c31e70de")
        command = [str(tool), "--binary", "-j", str(args.jobs), "--timing", "--assert", "-Wno-fatal",
                   "--top-module", "hawkeye_pio_replay_tb", "--Mdir", str(obj), "-CFLAGS", "-O2", f"-I{out}",
                   *sources, *map(str, ram_models), str(other[0]), str(memory), str(other[1]), str(out / "board_tb.sv")]
        helper.run_logged(command, project, out / "build.log", helper.verilator_environment(tool))
        capture = out / ("capture." + BASES[args.route][2])
        transcript = out / "run.log"
        helper.run_logged([str(obj / "Vhawkeye_pio_replay_tb"), f"+fixture={staged}", f"+capture={capture}",
                           "+timeout-ns=1920000000"], project, transcript)
        proof = score(transcript, capture, rows, args.route, args.ffmpeg, args.dec265, args.ldecod, args.variant)
        proof["prepared_recipe_sha256"] = recipe_pin
        if args.compare_control:
            control = json.loads(args.compare_control.read_bytes())
            proof["control_comparison"] = compare_control(control, proof)
        (out / "result.json").write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")
        print(out / "result.json")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
