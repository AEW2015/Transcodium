#!/usr/bin/env python3
"""Generate and replay an independently normalized native 4:2:2 texture fixture."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest, sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys

import numpy as np

from replay_prores import link, per_frame


WIDTH, HEIGHT, FRAMES = 3840, 2160, 6
RATE = 30
FFMPEG_OPTIONS = ["-nostdin", "-hide_banner", "-loglevel", "error"]


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def source(path):
    y, x = np.ogrid[:HEIGHT, :WIDTH]
    chroma_x = x[:, ::2] // 2
    with path.open("wb") as raw:
        for index in range(FRAMES):
            luma = (160 + ((x + 3 * y + 11 * index) % 503)
                    + ((x + 3 * index) // 7 + (y + index) // 11) % 2 * 192
                    + ((x + 2 * y + 3 * index) % 5) * 11)
            cb = 250 + ((chroma_x + 7 * index) // 91 % 2) * 460 + (y % 11) * 4
            cr = 235 + ((chroma_x + y // 2) // 97 % 2) * 475 + ((y + index) % 9) * 7
            for plane in (luma, cb, cr):
                raw.write(plane.astype("<u2").tobytes())


def scale(plane):
    # Match the donor's round-half-up box filter on each chroma or luma grid.
    words = plane.astype(np.uint16)
    return ((words[::2, ::2] + words[::2, 1::2]
             + words[1::2, ::2] + words[1::2, 1::2] + 2) >> 2).astype(np.uint8)


def scale_reference(uhd_path, i420_path, nv12_path, manifest):
    uhd_luma = WIDTH * HEIGHT
    with uhd_path.open("rb") as uhd, i420_path.open("wb") as i420, nv12_path.open("wb") as nv12:
        for frame in manifest["frames"]:
            y = np.frombuffer(uhd.read(uhd_luma), dtype=np.uint8).reshape(HEIGHT, WIDTH)
            uv = np.frombuffer(uhd.read(uhd_luma // 2), dtype=np.uint8).reshape(HEIGHT // 2, WIDTH)
            planes = tuple(scale(plane) for plane in (y, uv[:, ::2], uv[:, 1::2]))
            for label, plane in zip(("y", "cb", "cr"), planes, strict=True):
                payload = plane.tobytes()
                if sha256(payload).hexdigest() != frame["scaled_yuv420p"][label]:
                    raise ValueError(f"Scaled {label} disagrees with the donor box oracle")
                i420.write(payload)
            nv12.write(planes[0].tobytes())
            nv12.write(np.stack(planes[1:], axis=-1).tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--donor", type=Path, required=True)
    parser.add_argument("--control", type=Path, required=True, help="Control simulator build directory")
    parser.add_argument("--paired", type=Path, required=True, help="Paired simulator build directory")
    parser.add_argument("--ffmpeg", type=Path, required=True)
    parser.add_argument("--verilator", type=Path, required=True)
    args = parser.parse_args()
    out, donor, ffmpeg, verilator = (p.resolve() for p in (args.out, args.donor, args.ffmpeg, args.verilator))
    out.mkdir(parents=True)
    raw, movie = out / "source.yuv", out / "input.mov"
    source(raw)
    encode = [ffmpeg, *FFMPEG_OPTIONS, "-fflags", "+bitexact", "-f", "rawvideo", "-pixel_format",
              "yuv422p10le", "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(RATE), "-i", raw,
              "-frames:v", str(FRAMES), "-vf",
              "setparams=field_mode=prog:range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
              "-an", "-c:v", "prores_ks", "-threads:v", "1", "-profile:v", "standard", "-mbs_per_slice", "4",
              "-flags:v", "+bitexact", "-movflags", "+write_colr", "-video_track_timescale", "30000", movie]
    save_json(out / "provenance.json", {
        "generator": "moving 7x11 luma lattice with 5-pixel texture and native 4:2:2 chroma edges",
        "generator_sha256": digest(Path(__file__)), "source_sha256": digest(raw),
        "encode_command": list(map(str, encode)),
    })
    subprocess.run(encode, check=True)
    reference = out / "reference"
    subprocess.run([sys.executable, "-B", donor / "verify/prores_reference.py", reference,
                    "--input", movie, "--frames", str(FRAMES), "--ffmpeg", ffmpeg], check=True)
    manifest = json.loads((reference / "manifest.json").read_text())
    if max(entry["bytes"] for entry in manifest["packets"]) > 0x3fff80:
        raise ValueError("A compressed picture exceeds the donor's guarded packet extent")
    yuv, nv12 = out / "scaled.i420", out / "scaled.nv12"
    scale_reference(reference / "input.nv12", yuv, nv12, manifest)

    av1 = out / "av1-reference"
    subprocess.run([sys.executable, "-B", donor / "sim/av1/verify_dc_gop1080.py", av1, "--fixture", "raw",
                    "--input", yuv, "--verilator", verilator, "--ffmpeg", ffmpeg], check=True)
    av1_receipt = json.loads((av1 / "result.json").read_text())
    packets = av1_receipt["frame_id_bytes_cycles_to_last_cycles_to_first"]
    cases, oracle = out / "cases.txt", av1 / "hardware.obu"
    with cases.open("w") as stream:
        for index, (source_packet, av1_packet) in enumerate(zip(manifest["packets"], packets, strict=True)):
            if av1_packet[0] != index:
                raise ValueError(f"AV1 output sequence mismatch at picture {index}")
            print(f"camera_{index}", reference / "input.prores", source_packet["offset"], source_packet["bytes"],
                  nv12, index * (WIDTH // 2) * (HEIGHT // 2) * 3 // 2, av1_packet[1], file=stream)

    result = {"profile": manifest["profile"], "source_pts": [p["pts"] for p in manifest["packets"]],
              "time_base": manifest["time_base"], "scaled_nv12_sha256": digest(nv12),
              "av1_sha256": digest(oracle), "av1_reconstruction_sha256": av1_receipt["rtl_reconstruction_sha256"],
              "input_reconstruction_psnr_db_yuv": av1_receipt["input_reconstruction_psnr_db_yuv"], "runs": {}}
    check_trace = runpy.run_path(str(donor / "work/prores/dual-packet-slot-next/replay.py"))["read_events"]

    def replay(name, build):
        run = out / name
        run.mkdir()
        watchdog_ps = 700_000_000_000
        simulator, provenance = link(build.resolve(), run, 10000, True, credit_wrap=True, watchdog_ps=watchdog_ps)
        capture = run / "capture.obu"
        command = [simulator, cases, oracle, capture, "overlap", "5000", "300000"]
        save_json(run / "command.json", list(map(str, command)))
        trace_path = run / "trace.log"
        diagnostics = run / "diagnostics.log"
        with trace_path.open("wb") as trace, diagnostics.open("wb") as log:
            job = subprocess.run(command, stdout=trace, stderr=log, timeout=900)
        report = {"capture_sha256": digest(capture), "trace_sha256": digest(trace_path),
                  "exit_status": job.returncode, "watchdog_ps": watchdog_ps, **provenance}
        if job.returncode:
            report["diagnostics"] = diagnostics.read_text().splitlines()[-10:]
            return report
        if digest(capture) != result["av1_sha256"]:
            raise ValueError(f"{name} fenced AV1 differs from the independently verified encoder capture")
        events = check_trace(trace_path)
        report.update(events=events, input_time_base=manifest["time_base"], reported_timing_ps=events["owners"])
        report["per_frame"] = [per_frame(report, i, packet) for i, packet in enumerate(manifest["packets"])]
        return report

    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = {name: pool.submit(replay, name, build)
                 for name, build in (("control", args.control), ("paired", args.paired))}
        result["runs"] = {name: task.result() for name, task in tasks.items()}
    save_json(out / "result.json", result)
    if any(run["exit_status"] for run in result["runs"].values()):
        raise SystemExit(f"A joined simulation failed. See {out / 'result.json'}")


if __name__ == "__main__":
    main()
