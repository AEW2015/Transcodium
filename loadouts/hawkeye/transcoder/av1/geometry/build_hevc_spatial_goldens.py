#!/usr/bin/env python3
"""Extend the pinned restricted UHD HEVC fixture and build exact AV1 goldens."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zlib import crc32

import numpy as np

from replay_hevc_geometry import BASE, DONOR, FFMPEG, HEVC_CASE, HERE, digest

sys.path.insert(0, str(DONOR / "sim/hevc"))
from headers import inspect
from run_spatial_ctu import COLORS, PARAMS

DEC265 = DONOR / "work/1T/mc-camera-final/build/dec265/dec265"
WIDTH, HEIGHT = 3840, 2160
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2


def source_picture(index):
    row, column = np.ogrid[:68, :120]
    if index == 0:
        grid = np.broadcast_to((row % 4 == 1).astype(np.uint8), (68, 120))
    elif index == 1:
        grid = (2 * (row >= 28) + (column >= 72)) % 3
    else:
        grid = np.where((row < 5) | (column >= 112), 1,
                        np.where((18 <= row) & (row < 40) & (24 <= column) & (column < 80), 2, 0))
    palette = np.asarray(COLORS, dtype=np.uint8)
    planes = []
    for plane in range(3):
        step = 32 if plane == 0 else 16
        extent = HEIGHT if plane == 0 else HEIGHT // 2
        planes.append(palette[grid, plane].repeat(step, axis=0)[:extent].repeat(step, axis=1).tobytes())
    return b"".join(planes)


def access_units(data):
    starts = [m.start() for m in re.finditer(rb"\x00\x00+\x01\x46\x01", data)]
    if not starts or starts[0] != 0:
        raise ValueError("HEVC fixture must start with an access unit delimiter")
    return [data[left:right] for left, right in zip(starts, starts[1:] + [len(data)])]


def extend(out, gops):
    archive = json.loads((HEVC_CASE / "manifest.json").read_text())
    original = (HEVC_CASE / "input.hevc").read_bytes()
    if sha256(original).hexdigest() != archive["input_hevc_sha256"]:
        raise ValueError("The pinned 15 access units changed")
    stream = out / "input.hevc"
    common = [str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-threads", "1"]
    encode = [*common, "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", "3840x2160", "-r", "30",
              "-i", "pipe:0", "-c:v", "libx265", "-x265-params", PARAMS, "-f", "hevc", "pipe:1"]
    added = []
    with stream.open("wb") as output:
        output.write(original)
        for index in range(gops - 5):
            frame = source_picture(index)
            compressed = subprocess.check_output(encode, input=frame * 3)
            units = access_units(compressed)
            syntax = [nal["fields"]["slice_type"] for nal in inspect(compressed) if nal["nal"] < 32]
            if len(units) != 3 or syntax != ["I", "P", "P"] or max(map(len, units)) > 65536:
                raise ValueError(f"Unexpected restricted HEVC shape for GOP {index + 6}")
            added.append(sha256(frame).hexdigest())
            (out / f"gop-{index + 6}.hevc").write_bytes(compressed)
            output.write(compressed)
    raw = out / "input-uhd.i420"
    independent = out / "libde265-uhd.i420"
    ffmpeg_decode = [*common, "-f", "hevc", "-c:v", "hevc", "-i", str(stream),
                     "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", str(raw)]
    stock_decode = [str(DEC265), "-q", "-t", "1", "-o", str(independent), str(stream)]
    def decode(name, command):
        with (out / f"{name}-hevc.log").open("w") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)

    with ThreadPoolExecutor(max_workers=2) as workers:
        checks = [workers.submit(decode, name, command) for name, command in
                  (("ffmpeg", ffmpeg_decode), ("libde265", stock_decode))]
        for check in checks:
            check.result()
    if raw.stat().st_size != gops * 3 * FRAME_BYTES or digest(raw) != digest(independent):
        raise ValueError("Independent HEVC decoders differ in picture count or reconstruction")

    units = access_units(stream.read_bytes())
    if len(units) != 3 * gops:
        raise ValueError("Extended HEVC sequence has an incorrect picture count")
    frames = []
    with raw.open("rb") as visible:
        offset = 0
        for index, au in enumerate(units):
            pixels = visible.read(FRAME_BYTES)
            frame = {"sequence": index, "bytes": len(au), "sha256": sha256(au).hexdigest(),
                     "offset": offset, "inter": int(index % 3 != 0), "committed_slot": (index + 1) & 1,
                     "decoded_uhd_crc32": crc32(pixels), "decoded_uhd_sha256": sha256(pixels).hexdigest()}
            if index < 15:
                previous = archive["frames"][index]
                if any(frame[key] != previous[key] for key in ("bytes", "sha256", "decoded_uhd_crc32", "committed_slot")):
                    raise ValueError(f"Pinned access unit {index} or its reconstruction changed")
            elif frame["decoded_uhd_sha256"] != added[(index - 15) // 3]:
                raise ValueError(f"Added access unit {index} did not preserve the source picture")
            frames.append(frame)
            offset += len(au)
    distinct = len({picture["decoded_uhd_sha256"] for picture in frames})
    if distinct != gops:
        raise ValueError(f"Expected {gops} different decoded pictures, found {distinct}")
    (out / "au-lengths.txt").write_text("".join(f"{frame['bytes']}\n" for frame in frames))
    return {"input_hevc_sha256": digest(stream), "stock_uhd_sha256": {"ffmpeg": digest(raw), "libde265": digest(independent)},
            "distinct_uhd_pictures": distinct, "closed_gops": gops, "frames": frames,
            "encode": encode, "hevc_decoders": [ffmpeg_decode, stock_decode]}


def scale(out, frames):
    hd, qhd = out / "input-1080p.i420", out / "input-1440p.i420"
    with (out / "input-uhd.i420").open("rb") as source, hd.open("wb") as small, qhd.open("wb") as medium:
        for _ in frames:
            for width, height in ((3840, 2160), (1920, 1080), (1920, 1080)):
                image = np.frombuffer(source.read(width * height), dtype=np.uint8).reshape(height, width).astype(np.uint16)
                half = image[::2, ::2] + image[::2, 1::2] + image[1::2, ::2] + image[1::2, 1::2]
                small.write(((half + 2) >> 2).astype(np.uint8).tobytes())
                horizontal = np.empty((height, width * 2 // 3), dtype=np.uint16)
                horizontal[:, ::2] = 2 * image[:, ::3] + image[:, 1::3]
                horizontal[:, 1::2] = image[:, 1::3] + 2 * image[:, 2::3]
                area = np.empty((height * 2 // 3, width * 2 // 3), dtype=np.uint8)
                area[::2, :] = (2 * horizontal[::3, :] + horizontal[1::3, :] + 4) // 9
                area[1::2, :] = (horizontal[1::3, :] + 2 * horizontal[2::3, :] + 4) // 9
                medium.write(area.tobytes())
    return hd, qhd


def goldens(out, manifest):
    hd, qhd = scale(out, manifest["frames"])
    baseline = json.loads((BASE / "build-inputs.json").read_text())
    verilator = Path(baseline["command"][0])
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(verilator.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    commands = {
        "1080p": [DONOR / "sim/av1/verify_dc_gop1080.py", out / "1080p", "--fixture", "raw", "--input", hd,
                  "--ffmpeg", FFMPEG, "--verilator", verilator, "--no-stalls"],
        "1440p": [HERE / "replay_av1_1440.py", out / "1440p", "--input", qhd, "--bottom", "dc", "--no-stalls"],
        "uhd": [HERE / "replay_av1_uhd.py", out / "uhd", "--input", out / "input-uhd.i420"],
    }

    def run(item):
        name, options = item
        command = [sys.executable, "-B", *map(str, options)]
        with (out / f"{name}.log").open("w") as log:
            subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1200)
        result = out / name / "result.json"
        receipt = json.loads(result.read_text())
        if name == "1080p":
            lengths = [frame[1] for frame in receipt["frame_id_bytes_cycles_to_last_cycles_to_first"]]
            capture = result.parent / "hardware.obu"
            reconstruction = result.parent / "reconstruction.i420"
            frame_bytes = 1920 * 1080 * 3 // 2
            hashes = receipt["stock_decoder_sha256"]
            if not capture.read_bytes().startswith((HEVC_CASE / "expected.obu").read_bytes()):
                raise ValueError("The 1080p golden changed the pinned 15-picture OBU prefix")
        elif name == "1440p":
            lengths = [frame[1] for frame in receipt["frames"]]
            capture = result.parent / "capture.obu"
            reconstruction = result.parent / "rtl.i420"
            frame_bytes = 2560 * 1440 * 3 // 2
            hashes = receipt["decoders"]
        else:
            lengths = [frame["encoded_bytes"] for frame in receipt["continuous"]["pictures"]]
            capture = result.parent / "continuous.obu"
            reconstruction = result.parent / "continuous.i420"
            frame_bytes = FRAME_BYTES
            hashes = receipt["decoders"]
        if len(lengths) != len(manifest["frames"]) or len(set(hashes.values())) != 1 or sum(lengths) != capture.stat().st_size:
            raise ValueError(f"Incomplete or inconsistent AV1 golden for {name}")
        if reconstruction.stat().st_size != frame_bytes * len(lengths):
            raise ValueError(f"Incorrect visible AV1 reconstruction size for {name}")
        with reconstruction.open("rb") as raw:
            distinct = len({sha256(raw.read(frame_bytes)).hexdigest() for _ in lengths})
        if distinct != manifest["distinct_uhd_pictures"]:
            raise ValueError(f"AV1 reconstruction lost distinct HEVC pictures for {name}")
        with (out / f"cases-{name}.txt").open("w") as table:
            for frame, size in zip(manifest["frames"], lengths, strict=True):
                print(f"hevc_{frame['sequence']}", out / "input.hevc", frame["offset"], frame["bytes"],
                      frame["committed_slot"], frame["decoded_uhd_crc32"], size, file=table)
        return name, {"receipt": str(result), "obu_path": str(capture), "obu_sha256": digest(capture),
                      "stock_decoders": hashes, "packet_sizes": lengths, "distinct_reconstructions": distinct,
                      "replay_preparation": command}

    with ThreadPoolExecutor(max_workers=3) as workers:
        return dict(workers.map(run, commands.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--gops", type=int, choices=(6, 8), default=8)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True)
    manifest = extend(out, args.gops)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    manifest["av1"] = goldens(out, manifest)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(out / "manifest.json", flush=True)


if __name__ == "__main__":
    main()
