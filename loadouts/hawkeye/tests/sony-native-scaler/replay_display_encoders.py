#!/usr/bin/env python3
"""Encode the three contiguous Sony pictures emitted by the RTL presentation scaler."""

from argparse import ArgumentParser
from fractions import Fraction
from functools import partial
import json
from pathlib import Path
import re
import shutil
import subprocess

from replay import (FRAME_BYTES, HERE, LARGE_PACKET_CAPACITY, PROBE_TILE_CAPACITIES, build_packet_model,
                    compile_model, decode_exact, digest, fast_binary_range_writer, profiled_top, run_logged, score)


def interleave_chroma(i420):
    luma = 1920 * 1080
    chroma = luma // 4
    nv12 = bytearray(i420)
    nv12[luma::2] = i420[luma:luma + chroma]
    nv12[luma + 1::2] = i420[luma + chroma:]
    return nv12


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("present", "hevc_project", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    for tool in ("verilator", "ffmpeg", "dec265"):
        parser.add_argument(f"--{tool}", default=tool)
    args = parser.parse_args()
    verilator, args.ffmpeg, dec265 = [Path(shutil.which(getattr(args, name)) or getattr(args, name)).resolve(strict=True)
                                      for name in ("verilator", "ffmpeg", "dec265")]
    receipt = args.present / "result.json"
    setup = json.loads(receipt.read_text())
    args.frames, args.fps = 3, Fraction(30000, 1001)
    if (setup["first_contiguous_presentation_aus"] != [1, 2, 0] or setup["output_geometry"] != [1920, 1080] or
            [row["native_au"] for row in setup["surfaces"]] != [1, 2, 0] or
            [row["pts"] for row in setup["surfaces"]] != [0, 1001, 2002] or setup["time_base"] != [1, 30000]):
        raise ValueError("expected the original contiguous presentation scaler receipt")

    work = args.output
    work.mkdir(mode=0o700)
    av1_work = work / "av1"
    av1_work.mkdir()
    pcs = work / "display-scaled.i420"
    nv12 = work / "display-scaled.nv12"
    surfaces = []
    with pcs.open("wb") as planar, nv12.open("wb") as interleaved:
        for index, row in enumerate(setup["surfaces"]):
            picture = args.present / f"display-{index}.i420"
            if picture.stat().st_size != FRAME_BYTES or digest(picture) != row["scaled_i420_sha256"]:
                raise ValueError(f"{picture.name} does not match the exact RTL scaler capture")
            pixels = picture.read_bytes()
            planar.write(pixels)
            packed = work / f"display-{index}.nv12"
            payload = interleave_chroma(pixels)
            packed.write_bytes(payload)
            interleaved.write(payload)
            surfaces.append(packed)

    interval = partial(fast_binary_range_writer, skip_zero_shift=True, merge_regular_normalize=True)
    av1_model, verified, _ = build_packet_model(
        verilator, av1_work, PROBE_TILE_CAPACITIES[-1], LARGE_PACKET_CAPACITY, 118,
        testbench=partial(profiled_top, record_tile_length=True), range_variant=interval, luma_frequencies=22)
    av1 = work / "display-q118.av1.obu"
    av1_log = work / "av1-packets.log"
    run_logged([av1_model, nv12, av1, str(args.frames), "38", "4"], av1_log)
    av1_rows = [list(map(int, line.split())) for line in av1_log.read_text().splitlines() if re.fullmatch(r"\d+(?: \d+)*", line)]
    if [row[0] for row in av1_rows] != list(range(args.frames)) or sum(row[1] for row in av1_rows) != av1.stat().st_size:
        raise ValueError("the native AV1 encoder lost a picture boundary")
    decoded_av1, av1_decoders = decode_exact(args, av1, av1_work)
    av1_score = score(args, nv12, decoded_av1, av1_work)

    hevc_rtl = args.hevc_project / "codec-rtl"
    rtl = [hevc_rtl / name for name in ("hevc_pcm_encoder_pack4.sv", "avc_escape_pack4.sv", "header.hex", "prefixes.hex")]
    hevc_tb = HERE / "hevc_pcm_pack4_tb.cpp"
    hevc_model = compile_model(verilator, work, "hevc_pcm_encoder_pack4", [*rtl[:2], hevc_tb],
                               ['-GHEADER_FILE="codec-rtl/header.hex"', '-GPREFIX_FILE="codec-rtl/prefixes.hex"'])
    hevc = work / "display-pcm.hevc"
    rows = []
    with hevc.open("wb") as stream:
        for index, packed in enumerate(surfaces):
            packet = work / f"display-{index}.hevc"
            log = work / f"hevc-{index}.log"
            run_logged([hevc_model, packed, packet], log, cwd=args.hevc_project)
            match = re.fullmatch(r"HEVC_PCM_PACK4_PASS input_words=(\d+) output_bytes=(\d+) cycles=(\d+)\n", log.read_text())
            if not match or int(match[1]) != 783360 or int(match[2]) != packet.stat().st_size:
                raise ValueError("the native HEVC encoder lost a picture boundary")
            rows.append({"bytes": int(match[2]), "cycles": int(match[3]), "sha256": digest(packet)})
            with packet.open("rb") as data:
                shutil.copyfileobj(data, stream)

    ffmpeg_i420 = work / "ffmpeg-hevc.i420"
    libde_i420 = work / "libde265-hevc.i420"
    subprocess.run([args.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-threads", "2",
                    "-f", "hevc", "-i", hevc, "-f", "rawvideo", "-pix_fmt", "yuv420p", "-threads", "2", ffmpeg_i420], check=True)
    run_logged([dec265, "-q", "-t", "1", "-o", libde_i420, hevc], work / "libde265.log")
    expected = digest(pcs)
    if digest(ffmpeg_i420) != expected or digest(libde_i420) != expected:
        raise ValueError("decoded HEVC did not match every presentation-ordered FPGA scaler sample")
    result = {"scope": "Separate native RTL encoders fed by the original Sony presentation-order scaler capture",
              "hardware_run": False, "frames": args.frames, "time_base": setup["time_base"], "output_fps": str(args.fps),
              "presentation_receipt_sha256": digest(receipt), "surfaces": setup["surfaces"],
              "encoder_input_conversion": "I420 to NV12 byte interleave after RTL scaling", "scaled_i420_sha256": expected,
              "av1": {"frames": [{"bytes": row[1], "stripe_cycles": row[3]} for row in av1_rows],
                      "obu_sha256": digest(av1), "qindex": 118, "luma_frequency_window": 22,
                      "decoder_i420_sha256": av1_decoders, "vmaf": av1_score, "source_receipt_sha256": digest(verified)},
              "hevc": {"frames": rows, "stream_sha256": digest(hevc), "decoder_i420_sha256": {"ffmpeg": expected, "libde265": expected},
                       "exact_scaler_samples": FRAME_BYTES * args.frames,
                       "source_sha256": {file.name: digest(file) for file in (*rtl, hevc_tb)}}}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
