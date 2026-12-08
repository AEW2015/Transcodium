#!/usr/bin/env python3
"""Replay an accepted native Sony P decoder surface through scaler and encoder RTL."""

from argparse import ArgumentParser
from fractions import Fraction
from functools import partial
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
STRIPE = HERE.parents[1] / "transcoder/av1/mode/stripe_quality"
sys.path.insert(0, str(STRIPE))
from profile_stripe_tiles import fast_binary_range_writer, profiled_top
from run_stripe_quality import (FRAME_BYTES, LARGE_PACKET_CAPACITY, PROBE_TILE_CAPACITIES, SCALER,
                                build_packet_model, compile_model, decode_exact, digest, score)


def run_logged(command, log, *, cwd=None, stdin=None):
    with log.open("wb") as stream:
        subprocess.run(command, stdin=stdin, stdout=stream, stderr=subprocess.STDOUT, cwd=cwd, check=True)


def main():
    parser = ArgumentParser(description=__doc__)
    for key in ("decoded_uhd", "decoder_receipt", "hevc_project", "output"):
        parser.add_argument(key, type=lambda value: Path(value).resolve())
    for tool in ("verilator", "ffmpeg", "dec265"):
        parser.add_argument(f"--{tool}", default=tool)
    args = parser.parse_args()
    args.frames, args.fps = 1, Fraction(30000, 1001)
    tools = [Path(shutil.which(getattr(args, name)) or getattr(args, name)).resolve(strict=True)
             for name in ("verilator", "ffmpeg", "dec265")]
    verilator, args.ffmpeg, dec265 = tools
    native = json.loads(args.decoder_receipt.read_text())
    input_digest = digest(args.decoded_uhd)
    if (native["native_macroblocks_verified"] != 32400
            or native["visible_samples_matched"] != FRAME_BYTES * 4
            or len(native["native_vcl_terminate_checkpoints"]) != 8
            or input_digest != native["assembled_i420_sha256"]
            or args.decoded_uhd.stat().st_size != FRAME_BYTES * 4):
        raise ValueError("expected the complete native Sony AU3 picture and matching decoder receipt")

    work = args.output
    work.mkdir(mode=0o700)
    lint = work / "box-rounding.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/planar_box2_packed.sv"\n')
    scaler = compile_model(verilator, work, "planar_box2_packed", [SCALER, STRIPE / "planar_box2_camera_tb.cpp"],
                           ["-GINPUT_BYTES=16", lint])
    scaled = work / "sony-au3-scaled-1080.nv12"
    with args.decoded_uhd.open("rb") as stream:
        run_logged([scaler, scaled, "1"], work / "scaler.log", stdin=stream)
    if scaled.stat().st_size != FRAME_BYTES:
        raise ValueError("scaler output geometry differs")

    av1_work = work / "av1"
    av1_work.mkdir()
    interval_writer = partial(fast_binary_range_writer, skip_zero_shift=True, merge_regular_normalize=True)
    av1_model, stripe_receipt, _ = build_packet_model(
        verilator, av1_work, PROBE_TILE_CAPACITIES[-1], LARGE_PACKET_CAPACITY, 118,
        testbench=partial(profiled_top, record_tile_length=True), range_variant=interval_writer, luma_frequencies=22)
    av1 = work / "sony-au3-q118.av1.obu"
    av1_log = work / "av1-packets.log"
    run_logged([av1_model, scaled, av1, "1", "38", "4"], av1_log)
    pixels, av1_decoders = decode_exact(args, av1, av1_work)
    av1_score = score(args, scaled, pixels, av1_work)
    row, = [line for line in av1_log.read_text().splitlines() if re.fullmatch(r"\d+(?: \d+)*", line)]
    index, av1_bytes, _, stripe_cycles, *_ = map(int, row.split())
    if index != 0 or av1_bytes != av1.stat().st_size:
        raise ValueError("AV1 did not retire the complete picture")

    hevc_rtl = args.hevc_project / "codec-rtl"
    hevc_sources = [hevc_rtl / name for name in ("hevc_pcm_encoder_pack4.sv", "avc_escape_pack4.sv",
                                                "header.hex", "prefixes.hex")]
    hevc_tb = HERE / "hevc_pcm_pack4_tb.cpp"
    hevc_model = compile_model(verilator, work, "hevc_pcm_encoder_pack4", [*hevc_sources[:2], hevc_tb],
                               ['-GHEADER_FILE="codec-rtl/header.hex"', '-GPREFIX_FILE="codec-rtl/prefixes.hex"'])
    hevc = work / "sony-au3-pcm.hevc"
    hevc_log = work / "hevc-packets.log"
    run_logged([hevc_model, scaled, hevc], hevc_log, cwd=args.hevc_project)
    match = re.fullmatch(r"HEVC_PCM_PACK4_PASS input_words=(\d+) output_bytes=(\d+) cycles=(\d+)\n",
                        hevc_log.read_text())
    if not match:
        raise ValueError("HEVC packet retirement receipt differs")
    words, hevc_bytes, hevc_cycles = map(int, match.groups())
    if words != 783360 or hevc_bytes != hevc.stat().st_size:
        raise ValueError("HEVC did not retire the complete picture")

    ffmpeg_nv12, ffmpeg_i420 = (work / f"ffmpeg-hevc.{layout}" for layout in ("nv12", "i420"))
    libde_i420 = work / "libde265-hevc.i420"
    for layout, target in (("nv12", ffmpeg_nv12), ("yuv420p", ffmpeg_i420)):
        subprocess.run([args.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-threads", "2",
                        "-f", "hevc", "-i", hevc, "-f", "rawvideo", "-pix_fmt", layout, "-threads", "2", target],
                       check=True)
    run_logged([dec265, "-q", "-t", "1", "-o", libde_i420, hevc], work / "libde265.log")
    if ffmpeg_nv12.read_bytes() != scaled.read_bytes() or libde_i420.read_bytes() != ffmpeg_i420.read_bytes():
        raise ValueError("HEVC samples changed relative to the RTL scaler or independent decoder")
    result = {
        "scope": "One original Sony AU3 P picture through separate native decoder, scaler and encoder RTL simulations",
        "hardware_run": False, "frames": 1, "input": {"width": 3840, "height": 2160, "i420_sha256": input_digest,
                                                        "decoder_receipt_sha256": digest(args.decoder_receipt)},
        "scaler": {"width": 1920, "height": 1080, "nv12_sha256": digest(scaled), "rtl_sha256": digest(SCALER),
                   "visible_samples_matched": FRAME_BYTES},
        "av1": {"bytes": av1_bytes, "sha256": digest(av1), "qindex": 118, "luma_frequency_window": 22,
                "stripe_cycles": stripe_cycles, "i420_sha256": av1_decoders, "one_picture_vmaf": av1_score["mean"],
                "stripe_receipt_sha256": digest(stripe_receipt)},
        "hevc": {"bytes": hevc_bytes, "sha256": digest(hevc), "input_words": words, "cycles": hevc_cycles,
                 "i420_sha256": {"ffmpeg": digest(ffmpeg_i420), "libde265": digest(libde_i420)},
                 "lossless_visible_samples_matched": FRAME_BYTES,
                 "source_sha256": {path.name: digest(path) for path in [*hevc_sources, hevc_tb]}},
    }
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
