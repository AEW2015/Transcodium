#!/usr/bin/env python3
"""Continuously decode and score both recorded drone streams using one reference pass."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, ExitStack
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
from statistics import fmean
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
CAMERA = HERE.parents[3]
sys.path[:0] = [str(HERE), str(CAMERA/'host'), str(CAMERA/'verify')]
import media
from av2_benchmark import (MODEL, TICKS, VISIBLE_BYTES, compare, crop, decoder, ffmpeg,
                           file_hash, find_vmaf, latency, packets, pct, require)
from av_bitrate import statistics
from drone_profiles import PROFILES

KEY_HEADER = {"AV01": bytes.fromhex("12000a"), "AV02": bytes.fromhex("01081604")}


def _inspect(ivf, codec, rows, count):
    """Verify the native units against the capture before passing them to a decoder."""
    require(len(rows) == count, f"Missing {codec} capture rows")
    keys, sizes = [], []
    for i, packet in enumerate(packets(ivf, codec, count)):
        row = rows[i]
        key = packet.startswith(KEY_HEADER[codec])
        require(key == row["key"] and len(packet) == row["packet_bytes"] and
                sha256(packet).hexdigest() == row["packet_sha256"], f"Bad {codec} packet at {i}")
        require(0 <= row["first_cycles"] <= row["last_cycles"], f"Bad {codec} timing at {i}")
        sizes.append(len(packet))
        if key:
            keys.append(i)
    require(keys and keys[0] == 0, f"{codec} does not start with a keyframe")
    result = dict(codec=codec, frames=count, ivf_sha256=file_hash(ivf), native_bytes=sum(sizes),
                  peak_bytes=max(sizes), key_indices=keys, keyframes=len(keys),
                  mbps_at_30fps=sum(sizes)*240e-6/count)
    for event in ("first", "last"):
        result[f"first_pixel_to_{event}_tile_byte_ms"] = latency(
            row[f"{event}_cycles"]*1000/TICKS for row in rows)
    if count >= 30 and len(keys) < count:
        result["variation"], _ = statistics((sizes, set(keys)))
    return result


@contextmanager
def _child(command, **kwargs):
    # Neither a short decode nor a bad source hash may leave a pipe writer blocked.
    with subprocess.Popen(command, **kwargs) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.kill()


def _decoded(codec, proc, sink, count):
    """Relay the exact visible output and reject missing or extra decoded frames."""
    digest = sha256()
    with sink:
        for i in range(count):
            data = proc.stdout.read(VISIBLE_BYTES)
            require(len(data) == VISIBLE_BYTES, f"Short {codec} decode at {i}")
            digest.update(data)
            sink.write(data)
        require(not proc.stdout.read(1), f"Extra {codec} decoded data")
        require(proc.wait() == 0, f"{codec} decoder failed")
    return digest.hexdigest()


def _streams(folder, scratch, directory, capture, results):
    scene, count = capture["scene"], capture["count"]
    raw, visible = sha256(), sha256()
    tools = {"AV01": ffmpeg(), "AV02": decoder()}
    scorers, decoded = {}, {}
    # Independent pipes keep the decoder and source readers from blocking each
    # other. Each process receives one continuous stream, even across keyframes.
    with ThreadPoolExecutor(max_workers=2) as workers, ExitStack() as stack:
        for codec, binary in tools.items():
            src = folder/f"{codec}.ivf"
            cmd = ([binary, "--i420", "--output-bit-depth=8", "-o", "-", src] if codec == "AV02"
                   else [binary, "-nostdin", "-v", "error", "-xerror", "-c:v", "libdav1d",
                         "-i", src, "-vf", "crop=1920:1080:0:0", "-fps_mode", "passthrough",
                         "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1"])
            results[codec]["decoder_sha256"] = file_hash(Path(binary))
            proc = stack.enter_context(_child(cmd, stdout=subprocess.PIPE))
            reader, writer = os.pipe()
            with os.fdopen(reader, "rb"):
                sink = stack.enter_context(os.fdopen(writer, "wb"))
                cmd = [find_vmaf(), "-q", "-r", "/dev/fd/0", "-d", f"/dev/fd/{reader}",
                       "-w", "1920", "-h", "1080", "-p", "420", "-b", "8",
                       "--threads", "4", "--json", "--model", f"version={MODEL}",
                       "-o", scratch/f"{codec}.json"]
                scorers[codec] = stack.enter_context(
                    _child(cmd, stdin=subprocess.PIPE, pass_fds=(reader,)))
            decoded[codec] = workers.submit(_decoded, codec, proc, sink, count)

        with closing(media.iter_frames(scene, directory=directory, layout="padded")) as frames:
            for i in range(count):
                data = next(frames, None)
                require(data is not None, f"Missing reference at {i}")
                digest = sha256(data).hexdigest()
                require(all(capture["rows"][codec][i]["raw_sha256"] == digest for codec in tools),
                        f"Reference hash mismatch at {i}")
                pixels = crop(data)
                raw.update(data)
                visible.update(pixels)
                for proc in scorers.values():
                    proc.stdin.write(pixels)
            if count == media.FRAME_COUNTS[scene]:
                require(next(frames, None) is None, "Extra reference pictures")
        for proc in scorers.values():
            proc.stdin.close()
        for codec, proc in scorers.items():
            results[codec].update(decoded_visible_sha256=decoded[codec].result(),
                                  reference_sha256=raw.hexdigest(), visible_sha256=visible.hexdigest())
            require(proc.wait() == 0, f"{codec} VMAF failed")


def _quality(path, count):
    report = json.loads(path.read_text())
    values = []
    for i, row in enumerate(report["frames"]):
        value = float(row["metrics"]["vmaf"])
        require(i == row["frameNum"] and isfinite(value) and 0 <= value <= 100, f"Bad VMAF at {i}")
        values.append(value)
    require(len(values) == count, f"Incomplete {path.name} VMAF report")
    return dict(model=MODEL, vmaf_version=report["version"], mean_vmaf=fmean(values),
                p05_vmaf=pct(values, .05), min_vmaf=min(values), worst_index=values.index(min(values)),
                frames_above_90=sum(v > 90 for v in values))


def score(folder, directory=media.SOURCE):
    """Check capture.json and the two IVF streams. Publish results only after both pass."""
    folder = Path(folder)
    capture = json.loads((folder/"capture.json").read_text())
    scene, count = capture["scene"], capture["count"]
    require(scene in media.FRAME_COUNTS and 1 <= count <= media.FRAME_COUNTS[scene],
            "Expected a full drone clip or a prefix beginning at frame zero")
    require(capture.get("clock_hz", TICKS) == TICKS, "Unexpected encoder clock")
    if capture.get("source") == "SCU200 yuy8 LPDDR5 replay":
        require(capture.get("profile") in PROFILES and all(
            row.get("profile") == capture["profile"]
            for codec in KEY_HEADER for row in capture["rows"][codec]),
            "Unknown or inconsistent hardware replay profile")
    results = {k: v for k, v in capture.items() if k != "rows"}
    results["full_clip"] = count == media.FRAME_COUNTS[scene]
    for codec in KEY_HEADER:
        info = _inspect(folder/f"{codec}.ivf", codec, capture["rows"][codec], count)
        info.update(scene=scene, source=capture.get("source", "LPDDR playback"),
                    color=capture.get("color", "1920x1080 I420 8-bit limited"))
        results[codec] = info
    with TemporaryDirectory(dir=folder) as tmp:
        scratch = Path(tmp)
        _streams(folder, scratch, directory, capture, results)
        for codec in KEY_HEADER:
            results[codec].update(_quality(scratch/f"{codec}.json", count))
        results["comparison"] = compare(results["AV01"], results["AV02"])
        for codec in KEY_HEADER:
            (folder/codec).mkdir(exist_ok=True)
            (scratch/f"{codec}.json").replace(folder/codec/"scores.json")
        report = scratch/"results.json"
        report.write_text(json.dumps(results, indent=2)+"\n")
        report.replace(folder/report.name)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--directory", type=Path, default=media.SOURCE)
    args = parser.parse_args()
    summary = score(args.folder, args.directory)
    for key in KEY_HEADER:
        data = summary[key]
        print(f"{key} {data['frames']} frames, {data['mbps_at_30fps']:.6f} Mb/s, "
              f"VMAF {data['mean_vmaf']:.6f} mean, {data['p05_vmaf']:.6f} P05, "
              f"{data['frames_above_90']} above 90")
