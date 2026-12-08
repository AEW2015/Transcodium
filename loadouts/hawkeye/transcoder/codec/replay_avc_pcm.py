#!/usr/bin/env python3
"""Independently decode an all-IDR AVC stream emitted by the RTL PCM diagnostic."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

from generate_avc_headers import generate
from replay_prores import digest


WIDTH, HEIGHT = 1920, 1080
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("input", type=Path, help="Visible 8-bit 4:2:0 input pictures")
    parser.add_argument("--width", type=int, default=WIDTH)
    parser.add_argument("--height", type=int, default=HEIGHT)
    parser.add_argument("--input-format", choices=("i420", "nv12"), default="i420")
    parser.add_argument("--no-directed", action="store_true", help="Encode exactly the supplied fixture")
    parser.add_argument("--verilator", type=Path, required=True)
    parser.add_argument("--ffmpeg", type=Path, required=True)
    args = parser.parse_args()
    out, source, verilator, ffmpeg = (p.resolve() for p in (args.out, args.input, args.verilator, args.ffmpeg))
    width, height = args.width, args.height
    if width < 16 or width % 16 or height < 16 or height % 2:
        parser.error("PCM geometry requires a width multiple of 16 and an even height")
    mbs = (width // 16) * ((height + 15) // 16)
    luma_bytes = width * height
    frame_bytes = luma_bytes * 3 // 2
    if not source.stat().st_size or source.stat().st_size % frame_bytes:
        parser.error(f"The input must contain whole {width}x{height} pictures")
    out.mkdir(parents=True)
    here = Path(__file__).resolve().parent
    header = out / "avc_intra_pcm_headers.svh"
    generate(header, width=width, height=height)
    obj = out / "obj"
    tool_env = dict(os.environ)
    share = verilator.parents[1] / "share/verilator"
    if share.is_dir():
        tool_env.setdefault("VERILATOR_ROOT", str(share))
        tool_env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    build = [verilator, "--assert", "--cc", "--exe", "--build", "-j", "1", "--Mdir", obj,
             "--top-module", "avc_intra_pcm1080", f"-GFRAME_MBS={mbs}",
             "-CFLAGS", f"-DAVC_PCM_WIDTH={width} -DAVC_PCM_HEIGHT={height}",
             f"-I{out}", here / "avc_intra_pcm1080.sv",
             here / "avc_intra_pcm_tb.cpp"]
    with (out / "build.log").open("wb") as log:
        subprocess.run(build, env=tool_env, stdout=log, stderr=subprocess.STDOUT, check=True)

    fixture = out / "fixture.i420"
    # Prefix a directed PCM frame with the Annex B start-code pattern in visible samples.
    with fixture.open("wb") as raw, source.open("rb") as camera:
        if not args.no_directed:
            raw.write(bytes([0, 0, 1, 0, 0, 2, 0, 0, 3, 0, 0, 0, 0, 1, 255, 0]))
            raw.write(bytes([128]) * (frame_bytes - 16))
        if args.input_format == "nv12":
            while frame := camera.read(frame_bytes):
                raw.write(frame[:luma_bytes])
                raw.write(frame[luma_bytes::2])
                raw.write(frame[luma_bytes + 1::2])
        else:
            shutil.copyfileobj(camera, raw)
    capture, pixels = out / "capture.h264", out / "decoded.i420"
    run = [obj / "Vavc_intra_pcm1080", fixture, capture]
    with (out / "trace.tsv").open("wb") as log:
        subprocess.run(run, stdout=log, check=True, timeout=600)
    decode = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-c:v", "h264", "-i", capture,
              "-map", "0:v:0", "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", pixels]
    subprocess.run(decode, check=True)
    if digest(pixels) != digest(fixture):
        raise ValueError("Independent AVC decoder differs from the visible I_PCM input")
    headers = [ffmpeg, "-nostdin", "-v", "info", "-i", capture, "-map", "0:v:0", "-c", "copy", "-bsf:v",
               "trace_headers", "-f", "null", "-"]
    with (out / "headers.log").open("wb") as log:
        subprocess.run(headers, stderr=log, check=True)
    trace = (out / "headers.log").read_text()
    if any(marker not in trace for marker in ("Constrained Baseline", f"{width}x{height}", "Sequence Parameter Set",
                                               "Picture Parameter Set", "pic_init_qp_minus26")):
        raise ValueError("Expected the fixed profile and visible geometry in the decoder metadata")
    pulse = [tuple(map(int, line.split())) for line in (out / "trace.tsv").read_text().splitlines()]
    if [seq for seq, _, _ in pulse] != list(range(fixture.stat().st_size // frame_bytes)):
        raise ValueError("The encoder did not retire the directed picture and every input picture in order")
    movie = out / "capture.mp4"
    mux = [ffmpeg, "-nostdin", "-v", "error", "-r", "30", "-i", capture, "-map", "0:v:0", "-c", "copy",
           "-video_track_timescale", "30000", movie]
    subprocess.run(mux, check=True)
    check_timestamps = [ffmpeg, "-nostdin", "-v", "error", "-copyts", "-i", movie, "-map", "0:v:0", "-c", "copy",
                        "-f", "framehash", "-"]
    timestamps = subprocess.check_output(check_timestamps, text=True)
    (out / "mux-framehash.txt").write_text(timestamps)
    pts = [list(map(int, line.split(",")[1:4])) for line in timestamps.splitlines() if line and line[0] != "#"]
    if "#tb 0: 1/30000" not in timestamps or pts != [[1000 * i, 1000 * i, 1000] for i in range(len(pulse))]:
        raise ValueError("Muxed AVC did not preserve the expected 30 fps PTS/DTS and display order")
    (out / "result.json").write_text(json.dumps({
        "scope": f"{width}x{height} Constrained Baseline I_PCM-only framing diagnostic",
        "source_sha256": digest(source), "source_pixel_format": args.input_format,
        "fixture_sha256": digest(fixture), "elementary_sha256": digest(capture),
        "independent_decoded_sha256": digest(pixels), "generated_headers_sha256": digest(header),
        "muxed_mp4_sha256": digest(movie), "mux_time_base": "1/30000", "dts_pts_duration": pts,
        "frames": [{"sequence": idx, "bytes": count, "cycles": cycles} for idx, count, cycles in pulse],
        "reset": "passed", "directed_emulation_prevention_fixture": not args.no_directed,
        "commands": [list(map(str, cmd)) for cmd in (build, run, decode, headers, mux, check_timestamps)],
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
