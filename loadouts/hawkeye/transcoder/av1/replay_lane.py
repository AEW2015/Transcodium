#!/usr/bin/env python3
"""Replay a persona lane with fenced, translated DDR transactions in Verilator."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import subprocess


HERE = Path(__file__).resolve().parent
DONOR = HERE.parents[2] / "agilex5-hevc-av1"
FFMPEG = DONOR.parent / "pcie_dp_ddr_overlay_a5_es/capture/tools/ffmpeg"
HEVC_PLATFORM = DONOR / "work/platform/pcie-es-uhd-ddr-staged-native/codec"
HEVC_RTL = (
    "bank2b_axi_owner", "codec_ddr_packet_dualclock_owner_with_diag", "codec_ddr_packet_stager",
    "surface_axi_clock_bridge", "native_stream_async_fifo", "uhd_ddr_transcode_dualclock",
    "uhd_ddr_transcode", "uhd_surface_axi", "uhd_transcode", "ctu_transcode", "hevc_annexb",
    "hevc_annexb_ctu", "hevc_cabac_ctu_stream", "hevc_ctu_color_map", "hevc_horizontal_reference",
    "hevc_slice_header_reader", "av1_dc_gop1080", "av1_dc_intra8", "av1_tile_range_writer",
    "av1_bottom_luma_ac", "av1_luma_ac64", "planar_box2_packed", "nv12_down2",
)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def build(base, output, codec):
    manifest = json.loads((base / "build-inputs.json").read_text())
    source = base / "sources"
    sources = {path.name: digest(path) for path in source.iterdir()}
    if sources != manifest["built_sources"]:
        raise ValueError("Base replay build no longer matches its receipt")
    options = manifest["command"]
    top = options.index("--top-module") + 1
    command = options[:top] + ["prores_lane_sim"]
    command[command.index("--Mdir") + 1] = str(output / "obj")
    command[command.index("-j") + 1] = "3"
    local = [HERE.parent / "hawkeye_frame_pkg.sv", HERE.parent / "codec_lane_control.sv",
             HERE / "prores_lane_sim.sv", HERE / "prores_lane_sim.cpp"]
    prores_sources = [source / Path(arg).name for arg in options[top + 1:] if Path(arg).suffix in (".sv", ".v")]
    hevc_sources = [HEVC_PLATFORM / (name + ".sv") for name in HEVC_RTL]
    if codec == "hevc":
        sources = hevc_sources
        sources.extend(source / name for name in ("altera_reset_synchronizer.v", "altera_std_synchronizer_nocut.v"))
        command.extend(("-DHAWKEYE_TEST_HEVC", "-CFLAGS", "-DHAWKEYE_TEST_HEVC", f"-I{HEVC_PLATFORM}"))
    elif codec == "switch":
        selected = {path.name: path for path in prores_sources}
        for path in hevc_sources:
            previous = selected.get(path.name)
            if previous is None:
                selected[path.name] = path
            elif digest(path) != digest(previous) and path.name not in ("av1_dc_gop1080.sv", "nv12_down2.sv"):
                raise ValueError(f"Unreconciled source difference in common test: {path.name}")
        sources = list(selected.values())
        local.extend((HERE.parent / "persona_switch.sv", HERE / "codec_switch_model.sv"))
        command.extend(("-DHAWKEYE_TEST_SWITCH", "-CFLAGS", "-DHAWKEYE_TEST_SWITCH", f"-I{HEVC_PLATFORM}"))
    else:
        sources = prores_sources
    lanes = ("prores", "hevc") if codec == "switch" else (codec,)
    local.extend(HERE.parent / (lane + "_av1_persona_lane.sv") for lane in lanes)
    command.extend(str(path) for path in sources + local)
    tool = Path(command[0])
    env = dict(os.environ)
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (output / "build.log").open("w") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    return command, {str(path): digest(path) for path in sources + local}


def fixture_inputs(codec, fixture, output):
    if codec == "switch":
        subdir = output / "hevc-oracle"
        subdir.mkdir()
        prores, expected_pr, hashes_pr = fixture_inputs("prores", "original", output)
        hevc, expected_hevc, hashes_hevc = fixture_inputs("hevc", "original", subdir)
        a_name, a_file, a_offset, a_bytes, scaled, scaled_offset, a_out = prores.read_text().splitlines()[0].split()
        b_rows = [row.split() for row in hevc.read_text().splitlines()[:2]]
        cases = output / "cases.txt"
        with cases.open("w") as table:
            a = (a_name, "prores", a_file, a_offset, a_bytes, scaled, scaled_offset, 0, 0, a_out)
            print(*a, file=table)
            for name, source, offset, size, slot, crc, count in b_rows:
                print(name, "hevc", source, offset, size, "-", 0, slot, crc, count, file=table)
            print(*a, file=table)
        expected = output / "switch-oracle.obu"
        segment_a = expected_pr.read_bytes()[:int(a_out)]
        segment_b = expected_hevc.read_bytes()[:sum(int(row[-1]) for row in b_rows)]
        expected.write_bytes(segment_a + segment_b + segment_a)
        return cases, expected, {**hashes_pr, **hashes_hevc, expected_pr: digest(expected_pr)}
    if codec == "prores":
        donor = runpy.run_path(str(DONOR / "work/prores/dual-packet-slot-next/replay.py"))
        archive, oracle, hashes = donor["INPUTS"][fixture]
        return archive / "cases.txt", oracle, hashes
    full_archive = DONOR / "work/platform/ddr-gate2b-full-spatial"
    full = json.loads((full_archive / "manifest.json").read_text())
    if fixture == "full-synthetic":
        archive, manifest, input_key = full_archive, full, "input_hevc_sha256"
    else:
        archive = DONOR / "work/platform/ddr-gate2b-replay"
        manifest = json.loads((archive / "manifest.json").read_text())
        input_key = "input_sha256"
    source = archive / "input.hevc"
    oracle = archive / "expected.obu"
    cases = output / "cases.txt"
    hashes = {source: manifest[input_key], oracle: manifest["expected_obu_sha256"]}
    offset = 0
    with cases.open("w") as table:
        for frame in manifest["frames"]:
            reference = full["frames"][frame["sequence"]]
            if frame["sha256"] != reference["sha256"] or frame["committed_slot"] != reference["committed_slot"]:
                raise ValueError("The longer HEVC archive does not supply the matching reference CRC")
            print(f"hevc_{frame['sequence']}", source, offset, frame["bytes"], frame["committed_slot"],
                  reference["decoded_uhd_crc32"], frame["expected_obu_bytes"], file=table)
            offset += frame["bytes"]
    return cases, oracle, hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="paired or four-byte AV1 replay build")
    parser.add_argument("output", type=Path, help="new build and result directory")
    parser.add_argument("--fixture", choices=("original", "held-out", "full-synthetic"), default="original")
    parser.add_argument("--codec", choices=("prores", "hevc", "switch"), default="prores")
    args = parser.parse_args()
    if (args.codec == "hevc" and args.fixture == "held-out") or (args.codec == "prores" and args.fixture == "full-synthetic"):
        parser.error("choose a fixture supported by the specified codec")
    if args.codec == "switch" and args.fixture != "original":
        parser.error("the switching replay uses the original ProRes and six-picture HEVC fixture")
    base = args.base.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True)
    cases, oracle, hashes = fixture_inputs(args.codec, args.fixture, output)
    for path, expected in hashes.items():
        if digest(path) != expected:
            raise ValueError(f"Incorrect replay input {path}")

    build_command, local_sources = build(base, output, args.codec)
    capture = output / "capture.obu"
    run_command = [str(output / "obj/Vprores_lane_sim"), str(cases), str(oracle), str(capture)]
    with (output / "replay.log").open("w") as log:
        subprocess.run(run_command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1200)

    source = oracle.read_bytes()
    frames = cases.read_text().splitlines()
    expected_coded = source
    expected_pictures = len(frames)
    if len(frames) == 6:
        first_length = int(frames[0].split()[-1])
        expected_coded += source[:first_length] * 2
        expected_pictures += 2
    if capture.read_bytes() != expected_coded:
        raise ValueError("Captured stream differs from its encoded byte oracle")
    decoder_hashes = {}
    for decoder in ("libdav1d", "libaom-av1"):
        command = [str(FFMPEG), "-v", "error", "-f", "obu", "-c:v", decoder, "-i", str(capture),
                   "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"]
        raw = subprocess.check_output(command)
        if len(raw) != expected_pictures * 1920 * 1080 * 3 // 2:
            raise ValueError(f"{decoder} did not decode all {expected_pictures} pictures")
        decoder_hashes[decoder] = sha256(raw).hexdigest()
    if len(set(decoder_hashes.values())) != 1:
        raise ValueError("Independent AV1 decoders disagree")
    scope = "ProRes and HEVC persona DDR replay with a modeled PR loader" if args.codec == "switch" else \
        "One presented persona lane over modeled DDR"
    receipt = {"codec": args.codec, "fixture": str(cases), "scope": scope,
               "pictures": expected_pictures,
               "codec_mhz": 100, "memory_mhz": 200, "timing": "300 ns read / 80 ns write response",
               "build": build_command, "run": run_command,
               "base_receipt_sha256": digest(base / "build-inputs.json"), "local_sources": local_sources,
               "input_sha256": {str(path): hash_value for path, hash_value in hashes.items()},
               "oracle_sha256": digest(oracle), "capture_sha256": digest(capture), "decoders": decoder_hashes}
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    main()
