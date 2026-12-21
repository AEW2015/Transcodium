#!/usr/bin/env python3
"""Replay fixed-QP Main HEVC DC/PCM RTL and check independent reconstruction."""

import argparse
from pathlib import Path
import json
import os
import re
import runpy
import subprocess

import numpy as np

from hevc_cabac_encode import Cabac
from replay_pcm import (CODED_HEIGHT, DEC265, DONOR, FFMPEG, FRAME_BYTES, HEIGHT, HERE, PICTURES, RATE,
                        WIDTH, X265, digest, escape, to_ctus)


PLANES = ((HEIGHT, WIDTH, 16), (HEIGHT // 2, WIDTH // 2, 8), (HEIGHT // 2, WIDTH // 2, 8))


def split_planes(frame):
    offset = 0
    planes = []
    for height, width, _ in PLANES:
        planes.append(np.frombuffer(frame, dtype=np.uint8, count=width * height, offset=offset).reshape(height, width))
        offset += width * height
    return planes


def dc_block(recon, x, y, side, *, luma):
    above = recon[y - 1, x:x + side].astype(np.uint16) if y else None
    left = recon[y:y + side, x - 1].astype(np.uint16) if x else None
    if above is None:
        above = np.full(side, int(left[0]) if left is not None else 128, dtype=np.uint16)
    if left is None:
        left = np.full(side, above[0], dtype=np.uint16)
    dc = (int(above.sum() + left.sum()) + side) // (2 * side)
    result = np.full((side, side), dc, dtype=np.uint8)
    if luma:
        result[0, :] = (above + 3 * dc + 2) // 4
        result[:, 0] = (left + 3 * dc + 2) // 4
        result[0, 0] = (int(above[0] + left[0]) + 2 * dc + 2) // 4
    return result


def encode_frame(frame, header, max_error):
    planes = split_planes(frame)
    padded = [np.pad(plane, ((0, -plane.shape[0] % side), (0, 0)), mode="edge")
              for plane, (_, _, side) in zip(planes, PLANES, strict=True)]
    recon = [np.empty_like(plane) for plane in padded]
    cabac = Cabac()
    pcm_count, max_observed = 0, 0
    for row in range(CODED_HEIGHT // 16):
        for column in range(WIDTH // 16):
            blocks, error = [], 0
            for plane, surface, (_, _, side) in zip(padded, recon, PLANES, strict=True):
                y, x = row * side, column * side
                source = plane[y:y + side, x:x + side]
                pred = dc_block(surface, x, y, side, luma=side == 16)
                error = max(error, int(np.max(np.abs(source.astype(np.int16) - pred))))
                blocks.append((source, pred, surface[y:y + side, x:x + side]))
            use_pcm = error > max_error
            cabac.regular(0, 1)
            cabac.terminate(use_pcm)
            if use_pcm:
                pcm_count += 1
                cabac.finish(trailing=True)
                for source, _, destination in blocks:
                    destination[:] = source
                    cabac.bytes.extend(source.tobytes())
                cabac.restart()
            else:
                max_observed = max(max_observed, error)
                cabac.regular(1, 1)
                cabac.bypass(1)
                cabac.bypass(0)
                cabac.regular(2, 0)
                cabac.regular(3, 0)
                cabac.regular(3, 0)
                cabac.regular(4, 0)
                for _, pred, destination in blocks:
                    destination[:] = pred
            cabac.terminate(row == 67 and column == 119)
    cabac.finish(trailing=True)
    visible = b"".join(plane[:height].tobytes() for plane, (height, _, _) in zip(recon, PLANES, strict=True))
    return header + escape(cabac.bytes), visible, {
        "pcm": pcm_count, "dc": 120 * 68 - pcm_count, "maximum_absolute_error": max_observed,
    }


def directed_frames(count):
    for index in range(count):
        rng = np.random.default_rng(42136 + index)
        planes = [np.full((height, width), 128 if index == 0 else 128 + index, dtype=np.uint8)
                  for height, width, _ in PLANES]
        if index != 0:
            for plane, (_, _, side) in zip(planes, PLANES, strict=True):
                for row, column in ((0, 0), (0, 30), (9, 0), (9, 11), (63, 119), (67, 119)):
                    if column * side >= plane.shape[1]:
                        continue
                    block = plane[row * side:(row + 1) * side, column * side:(column + 1) * side]
                    block[:] = rng.integers(0, 256, size=block.shape, dtype=np.uint8)
        yield b"".join(plane.tobytes() for plane in planes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Packed I420 at the visible 1920x1080 size")
    parser.add_argument("out", type=Path)
    parser.add_argument("--pcm-run", required=True, type=Path, help="Qualified PCM build providing fixed parameter sets")
    parser.add_argument("--verilator", required=True, type=Path)
    parser.add_argument("--directed", action="store_true")
    parser.add_argument("--max-error", type=int, default=8, choices=range(256), metavar="0..255")
    args = parser.parse_args()
    source, out, pcm_run, verilator = (item.resolve() for item in (args.source, args.out, args.pcm_run, args.verilator))
    if not args.directed and source.stat().st_size != FRAME_BYTES * PICTURES:
        parser.error("source must contain six whole visible I420 frames")
    out.mkdir(parents=True)
    if args.directed:
        source = out / "directed.i420"
        with source.open("wb") as stream:
            stream.writelines(directed_frames(PICTURES))
    header_text = (pcm_run / "header.hex").read_text()
    header = bytes(int(value, 16) for value in header_text.splitlines())
    (out / "header.hex").write_text(header_text)

    commands = {}

    def run(name, argv, env=None):
        commands[name] = argv = list(map(str, argv))
        with (out / f"{name}.log").open("wb") as log:
            subprocess.run(argv, cwd=out, env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=600)

    samples = out / "samples.raw"
    oracle = out / "oracle.hevc"
    reconstruction = out / "oracle.i420"
    frames = []
    with source.open("rb") as input_frames, samples.open("wb") as ordered, oracle.open("wb") as bitstream, \
            reconstruction.open("wb") as reconstructed:
        while frame := input_frames.read(FRAME_BYTES):
            stream, result, info = encode_frame(frame, header, args.max_error)
            ordered.write(to_ctus(frame))
            bitstream.write(stream)
            reconstructed.write(result)
            frames.append({"bytes": len(stream), **info})

    env = dict(os.environ)
    share = verilator.parents[1] / "share/verilator"
    if share.is_dir():
        env.setdefault("VERILATOR_ROOT", str(share))
        env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    obj = out / "obj"
    run("build", [verilator, "--assert", "--cc", "--exe", "--build", "-j", 2, "--top-module",
                  "hevc_intra_dc_encoder", f"-GHEADER_BYTES={len(header)}", f"-GMAX_ERROR=8'd{args.max_error}",
                  f"-I{DONOR / 'rtl/hevc'}", "-CFLAGS", "-DHEVC_INTRA_DC", "--Mdir", obj,
                  HERE / "hevc_intra_dc_encoder.sv", HERE / "hevc_cabac_writer.sv", HERE / "hevc_pcm_tb.cpp"], env)
    capture, muxed = out / "capture.hevc", out / "capture.mp4"
    run("rtl", [obj / "Vhevc_intra_dc_encoder", samples, capture])
    if digest(capture.read_bytes()) != digest(oracle.read_bytes()):
        raise ValueError("The RTL CABAC stream differs from the software coding and prediction model")
    cycles = re.findall(r"frame=(\d+) bytes=(\d+) stalled_cycles=(\d+)", (out / "rtl.log").read_text())
    for index, (row, stats) in enumerate(zip(cycles, frames, strict=True)):
        sequence, size, elapsed = map(int, row)
        if (sequence, size) != (index, stats["bytes"]):
            raise ValueError("The RTL byte count or frame order differs")
        stats["cycles"] = elapsed

    ff = [FFMPEG, "-nostdin", "-v", "error", "-xerror"]
    run("mux", ff + ["-r", RATE, "-i", capture, "-c", "copy", "-video_track_timescale", 30000, muxed])
    run("mux-times", ff + ["-copyts", "-i", muxed, "-map", "0:v:0", "-c", "copy", "-f", "framehash", "-"])
    form = (out / "mux-times.log").read_text()
    times = [list(map(int, line.split(",")[1:4])) for line in form.splitlines() if line and line[0] != "#"]
    if "#tb 0: 1/30000" not in form or times != [[i * 1000, i * 1000, 1000] for i in range(len(frames))]:
        raise ValueError("Container timestamps changed")
    decoder_hashes = {}
    for name, command in (
        ("ffmpeg", ff + ["-i", muxed, "-pix_fmt", "yuv420p", "-f", "rawvideo"]),
        ("libde265", [DEC265, "-q", "-t", 0, "-o"]),
    ):
        decoded = out / f"decoded-{name}.i420"
        run(f"decode-{name}", command + [decoded] + ([capture] if name == "libde265" else []))
        decoder_hashes[name] = digest(decoded.read_bytes())
        if decoder_hashes[name] != digest(reconstruction.read_bytes()):
            raise ValueError(f"{name} reconstructed different predicted samples")

    anchor, anchor_decoded = out / "x265-qp24.hevc", out / "x265-decoded.i420"
    run("x265", ff + ["-f", "rawvideo", "-framerate", RATE, "-video_size", f"{WIDTH}x{HEIGHT}",
                     "-pixel_format", "yuv420p", "-i", source, "-c:v", "libx265", "-profile:v", "main",
                     "-x265-params", X265 + ":keyint=1:min-keyint=1", "-f", "hevc", anchor])
    run("decode-anchor", ff + ["-i", anchor, "-pix_fmt", "yuv420p", "-f", "rawvideo", anchor_decoded])
    score = runpy.run_path(str(HERE.parent / "reference/software_references.py"))["score"]
    result = {"scope": "Main HEVC all-IDR QP24, zero-residual intra DC with I_PCM fallback",
              "input_sha256": digest(source.read_bytes()), "capture_sha256": digest(capture.read_bytes()),
              "header_sha256": digest(header), "maximum_configured_error": args.max_error,
              "bitrate_bits_per_second": capture.stat().st_size * 8 * RATE / len(frames),
              "x265_bitrate_bits_per_second": anchor.stat().st_size * 8 * RATE / len(frames),
              "rtl_quality": score(source, reconstruction), "x265_quality": score(source, anchor_decoded),
              "mux_pts_dts_duration_1_30000": times, "decoded_sha256": decoder_hashes, "frames": frames,
              "commands": commands}
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
