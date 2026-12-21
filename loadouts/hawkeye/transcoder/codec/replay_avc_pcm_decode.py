#!/usr/bin/env python3
"""Check the restricted AVC input decoder against PCM and ordinary CAVLC access units."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from generate_avc_headers import generate
from replay_avc_pcm import HEIGHT, WIDTH
from replay_prores import digest


AUD = rb"\x00\x00(?:\x00)?\x01\x09"


def access_units(data):
    offsets = [match.start() for match in re.finditer(AUD, data)]
    if not offsets or offsets[0]:
        raise ValueError("Input must begin with an Annex B AUD")
    return [data[first:last] for first, last in zip(offsets, offsets[1:] + [len(data)], strict=True)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--encoder-run", type=Path, required=True)
    parser.add_argument("--width", type=int, default=WIDTH)
    parser.add_argument("--height", type=int, default=HEIGHT)
    parser.add_argument("--verilator", type=Path, required=True)
    parser.add_argument("--ffmpeg", type=Path, required=True)
    args = parser.parse_args()
    width, height = args.width, args.height
    if width < 16 or width % 16 or height < 16 or height % 2:
        parser.error("PCM geometry requires a width multiple of 16 and an even height")
    mbs = width // 16 * ((height + 15) // 16)
    frame_bytes = width * height * 3 // 2
    out, encoder, verilator, ffmpeg = (p.resolve() for p in (args.out, args.encoder_run, args.verilator, args.ffmpeg))
    out.mkdir(parents=True)
    source = encoder / "fixture.i420"
    expected = (encoder / "decoded.i420").read_bytes()
    captures = access_units((encoder / "capture.h264").read_bytes())
    if len(expected) != len(captures) * frame_bytes or len(captures) < 2:
        raise ValueError("The independent decoder did not establish one reference surface per I_PCM access unit")
    stock = out / "stock-idr-p.h264"
    generate_stock = [ffmpeg, "-nostdin", "-v", "error", "-f", "rawvideo", "-pixel_format", "yuv420p",
                      "-video_size", f"{width}x{height}", "-framerate", "30", "-i", source, "-frames:v", "3", "-an",
                      "-c:v", "libx264", "-profile:v", "baseline", "-preset", "veryfast", "-threads:v", "1",
                      "-qp", "30", "-x264-params", "bframes=0:cabac=0:ref=1:keyint=3:min-keyint=3:scenecut=0:"
                      "open-gop=0:aud=1:repeat-headers=1", "-f", "h264", stock]
    subprocess.run(generate_stock, check=True)
    stock_check = [ffmpeg, "-nostdin", "-v", "info", "-xerror", "-i", stock, "-vf", "showinfo", "-f", "null", "-"]
    stock_log = out / "stock-decoder.log"
    with stock_log.open("wb") as log:
        subprocess.run(stock_check, stderr=log, check=True)
    frames = re.findall(r"\btype:([IPB])\b", stock_log.read_text())
    if frames != ["I", "P", "P"] or "Constrained Baseline" not in stock_log.read_text():
        raise ValueError("Stock AVC negative fixture must be a valid Constrained Baseline I/P/P stream")
    audit = [ffmpeg, "-nostdin", "-v", "info", "-i", stock, "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"]
    stock_headers = out / "stock-headers.log"
    with stock_headers.open("wb") as log:
        subprocess.run(audit, stderr=log, check=True)
    entropy = re.findall(r"entropy_coding_mode_flag\s+\d+\s+=\s+(\d+)", stock_headers.read_text())
    if not entropy or set(entropy) != {"0"}:
        raise ValueError("Stock AVC negative fixture did not use CAVLC")

    jobs = [("accepted-initial", captures[0], 0, True)]
    jobs.extend((f"unsupported-stock-{index}-{kind}", payload, 0x20, False)
                for index, (payload, kind) in enumerate(zip(access_units(stock.read_bytes()), frames, strict=True)))
    jobs.append(("truncated-after-provisional-write", captures[1][:-1], 0x23, True))
    jobs.extend((f"accepted-{index}", payload, 0, True) for index, payload in enumerate(captures[1:], 1))
    work = out / "jobs.txt"
    with work.open("w") as listing:
        for label, data, status, provisional in jobs:
            path = out / f"{label}.h264"
            path.write_bytes(data)
            print(path, status, int(provisional), file=listing)

    here = Path(__file__).resolve().parent
    generate(out / "avc_intra_pcm_headers.svh", width=width, height=height)
    tool_env = dict(os.environ)
    share = verilator.parents[1] / "share/verilator"
    if share.is_dir():
        tool_env.setdefault("VERILATOR_ROOT", str(share))
        tool_env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    obj = out / "obj"
    compile_rtl = [verilator, "--assert", "--cc", "--exe", "--build", "-j", "1", "--Mdir", obj,
                   f"-GFRAME_MBS={mbs}", "-CFLAGS", f"-DAVC_PCM_WIDTH={width} -DAVC_PCM_HEIGHT={height}",
                   "--top-module", "avc_intra_pcm_decode1080", f"-I{out}", here / "avc_intra_pcm_decode1080.sv",
                   here / "avc_intra_pcm_decode_tb.cpp"]
    with (out / "build.log").open("wb") as log:
        subprocess.run(compile_rtl, env=tool_env, stdout=log, stderr=subprocess.STDOUT, check=True)
    capture = out / "rtl-decoded.i420"
    rtl = [obj / "Vavc_intra_pcm_decode1080", work, capture]
    trace = out / "trace.tsv"
    with trace.open("wb") as log:
        subprocess.run(rtl, stdout=log, check=True, timeout=600)
    if capture.read_bytes() != expected:
        raise ValueError("RTL published I_PCM surfaces differ from the independent decoded video")
    rows = [tuple(map(int, row.split())) for row in trace.read_text().splitlines()]
    checked = []
    for index, ((label, packet, status, provisional), row) in enumerate(zip(jobs, rows, strict=True)):
        seq, observed_status, bytes_received, pixel_writes, cycles = row
        if row[:3] != (index, status, len(packet)) or bool(pixel_writes) != provisional:
            raise ValueError(f"Scoreboard disagreed at {label}: {row}")
        checked.append({"sequence": seq, "case": label, "status": observed_status, "input_bytes": bytes_received,
                        "provisional_bytes": pixel_writes, "cycles": cycles})
    (out / "result.json").write_text(json.dumps({
        "scope": f"{width}x{height} Annex B I_PCM-only diagnostic; exact supported headers and one IDR slice per AU",
        "stock_avc_profile": "Constrained Baseline CAVLC I/P/P", "stock_avc_sha256": digest(stock),
        "independent_decoded_sha256": digest(encoder / "decoded.i420"), "rtl_decoded_sha256": digest(capture),
        "jobs": checked, "commands": [list(map(str, cmd)) for cmd in (generate_stock, stock_check, audit, compile_rtl, rtl)],
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
