#!/usr/bin/env python3
"""Replay the UHD column transpose and optionally measure one original picture's order."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from replay_wide_av1_transport import replace


HERE = Path(__file__).resolve().parent
ADAPTER = "prores_luma_column_raster"
DECODER = "prores_frame_half_nv12"
NATIVE_SOURCES = ("prores_uhd_parser", "prores_coefficients", "prores_idct8_1d", "prores_idct8x8", "prores_plane_decode",
                  "prores_frame_decode_worker", "prores_frame_decode", "prores_nv12", "prores_half_nv12_columns", DECODER)
CLIP_SHA = "c5db7a63f1e9ef1b6cd6462f660b1cb4808d06aa6f01efe09488b4b4db2da35b"
FIRST_PACKET_SHA = "9b3af093bdfd980d72c135857e39a3a93b92e2a4134206d9294bf156ec12d451"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def simulation(work, verilator, environment, top, sources, marker, *arguments, strict=False, cases=1, warnings=()):
    work.mkdir()
    obj = work / "obj"
    command = [verilator, "--cc", "--exe", "--build", "-j", "1", "--top-module", top, "--Mdir", obj]
    with (work / "build.log").open("xb") as log:
        subprocess.run([*command, *(["-Wall"] if strict else []), *warnings, *sources], env=environment,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)
    observed = subprocess.check_output([obj / f"V{top}", *arguments], text=True, timeout=90)
    (work / "run.log").write_text(observed)
    rows = re.findall(rf"^{marker} (.+)$", observed, re.M)
    if len(rows) != cases:
        raise ValueError(f"expected {cases} {marker} transcripts")
    print(observed.rstrip(), flush=True)
    counts = [{key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", row)} for row in rows]
    return counts[0] if cases == 1 else counts


def native_source_probe(source):
    staged = replace(source, "    output logic [4:0] done_status\n", """    output logic [4:0] done_status,
    output logic probe_valid, probe_ready,
    output logic [1:0] probe_plane,
    output logic [11:0] probe_x, probe_y,
    output logic [3:0] probe_count,
    output logic [63:0] probe_data
""")
    return replace(staged, "    logic [63:0] norm_data;", """    logic [63:0] norm_data;

    // Observe the existing normalization link without changing its ready/valid control.
    assign probe_valid = norm_valid;
    assign probe_ready = norm_ready;
    assign probe_plane = norm_plane;
    assign probe_x = norm_x;
    assign probe_y = norm_y;
    assign probe_count = norm_count;
    assign probe_data = norm_data;""")


def camera_frame(output, clip, ffmpeg):
    if digest(clip) != CLIP_SHA:
        raise ValueError("the selected Blackmagic ProRes LT original has changed")
    packet, stock = output / "private-first.icpf", output / "private-stock-first.yuv"
    ffmpeg = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-cpuflags", "0", "-threads", "1", "-i", clip,
              "-map", "0:v:0", "-frames:v", "1"]
    subprocess.run([*ffmpeg, "-c:v", "copy", "-f", "data", packet], check=True, timeout=60)
    subprocess.run([*ffmpeg, "-pix_fmt", "yuv422p10le", "-threads:v", "1", "-f", "rawvideo", stock], check=True, timeout=60)
    if digest(packet) != FIRST_PACKET_SHA or stock.stat().st_size != 3840 * 2160 * 4:
        raise ValueError("original camera packet or stock UHD geometry differs")
    return packet, stock


def audit_original(args, verilator, environment):
    packet, stock = camera_frame(args.output, args.clip, args.ffmpeg)
    original = [args.native_project / "codec-rtl" / f"{name}.sv" for name in NATIVE_SOURCES]
    instrumented = args.output / f"{DECODER}.sv"
    instrumented.write_text(native_source_probe(original[-1].read_text()))
    bench = HERE / "prores_normalized_luma_order_tb.cpp"
    coverage = simulation(args.output / "native", verilator, environment, DECODER, (*original[:-1], instrumented, bench),
                          "PRORES_NATIVE_LUMA_ORDER_EXACT", packet, stock)
    if coverage["luma_columns"] != 1036800 or coverage["worker_mask"] != 15:
        raise ValueError("the original native frame did not exercise the complete four-worker raster")
    return {"source_sha256": {path.name: digest(path) for path in original}, "probe_sha256": digest(instrumented),
            "testbench_sha256": digest(bench), "original_clip_sha256": CLIP_SHA, "first_packet_sha256": FIRST_PACKET_SHA,
            "stock_picture_sha256": digest(stock), "coverage": coverage}


def main():
    parser = ArgumentParser(description=__doc__)
    local_path = lambda value: Path(value).resolve()
    parser.add_argument("output", type=local_path)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--native-project", type=local_path)
    parser.add_argument("--clip", type=local_path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    if bool(args.native_project) != bool(args.clip):
        parser.error("provide both --native-project and --clip to audit the original camera frame")
    args.output.mkdir(mode=0o700)
    helpers = run_path(str(HERE.parents[3] / "tests/hevc-native-replay/replay.py"))
    verilator = helpers["resolve_tool"](args.verilator)
    environment = helpers["verilator_environment"](verilator)
    files = (HERE / f"{ADAPTER}.sv", HERE / f"{ADAPTER}_tb.cpp")
    coverage = simulation(args.output / "adapter", verilator, environment, ADAPTER, files, "PRORES_LUMA_RASTER_EXACT", strict=True)
    if coverage["raster_pixels"] != 8417280 or coverage["frame_markers"] != 1:
        raise ValueError("standalone transpose missed pixel or frame coverage")
    result = {"scope": "UHD normalized ProRes luma coordinates and standalone transpose RTL", "physical": False,
              "adapter": {"sha256": {path.name: digest(path) for path in files}, "coverage": coverage,
                          "geometry": {"group_rows": 16, "live_slots": 2, "banks": 8, "bank_bits": 64,
                                       "words_per_bank": 2048, "live_payload_bytes": 122880, "declared_bytes": 131072}}}
    if args.native_project:
        result["original_decoder_port"] = audit_original(args, verilator, environment)
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
