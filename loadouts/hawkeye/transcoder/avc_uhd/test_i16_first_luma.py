#!/usr/bin/env python3
"""Check actual Sony first Intra16 luma blocks through the RTL pixel pipeline."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from scaling.verify_scaling_lists import expected_from_trace, zigzag
from test_display_order import simulate, simulator_options
from test_reconstruct_block import pack


WIDTH = 3840
HEIGHT = 2160


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def software_frame_strips(clip, ffmpeg, log, width=4, skip_deblock=False):
    filtering = ["-skip_loop_filter", "all"] if skip_deblock else []
    command = [ffmpeg, "-nostdin", "-v", "info", "-xerror", "-copyts", "-noautorotate", "-skip_frame", "nointra", *filtering,
               "-i", clip, "-map", "0:v:0", "-vf", f"crop={width}:{HEIGHT}:0:0,showinfo", "-fps_mode", "passthrough", "-f", "rawvideo",
               "-pix_fmt", "yuv420p", "-"]
    frame_bytes = width * HEIGHT * 3 // 2
    frames = []
    with log.open("wb") as diagnostics, subprocess.Popen(command, stdout=subprocess.PIPE, stderr=diagnostics) as process:
        while (frame := process.stdout.read(frame_bytes)):
            if len(frame) != frame_bytes:
                raise ValueError("partial reference strip from stock FFmpeg")
            frames.append(frame)
        if process.wait():
            raise RuntimeError(f"stock FFmpeg decode failed: {log.read_text()[-2000:]}")
    entries = [(int(index), int(pts)) for index, pts in re.findall(r"\bn:\s*(\d+)\s+pts:\s*(-?\d+)", log.read_text())]
    if [index for index, _ in entries] != list(range(len(frames))) or len({pts for _, pts in entries}) != len(frames):
        raise ValueError("stock FFmpeg picture identities are incomplete or ambiguous")
    return {pts: frame for (_, pts), frame in zip(entries, frames, strict=True)}


def software_pixels(clip, ffmpeg, log, width=4, skip_deblock=False):
    frames = software_frame_strips(clip, ffmpeg, log, width, skip_deblock)
    return {pts: [frame[width*y:width*(y+width)] for y in range(0, HEIGHT, 16)] for pts, frame in frames.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path, help="original Sony MP4")
    parser.add_argument("manifest", type=Path, help="native AVC packet_manifest.json")
    parser.add_argument("dc", type=Path, help="verified normalized-levels-with-pps.json")
    parser.add_argument("ac", type=Path, help="verified AC normalized-levels.json")
    parser.add_argument("headers", type=Path, help="FFmpeg trace_headers log from the original clip")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--receipt", type=Path, help="save path-free verification results as JSON")
    simulator_options(parser)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    if digest(args.clip) != manifest["source_sha256"]:
        parser.error("clip differs from the checked native AVC packet manifest")
    ffmpeg = shutil.which(args.ffmpeg)
    if not ffmpeg:
        parser.error("stock FFmpeg is required")
    dc = json.loads(args.dc.read_text())
    ac = json.loads(args.ac.read_text())["blocks"]
    if dc["scan_to_raster"] != zigzag(4):
        parser.error("expected the progressive 4×4 residual scan")
    scan = dc["scan_to_raster"]
    weights = {pps: [weight for _, _, _, weight in sorted((row for row in rows if row[0] == 0),
                                                        key=lambda row: row[2])]
               for pps, (_, _, rows) in expected_from_trace(args.headers).items()}
    total = sha256()
    with TemporaryDirectory(prefix="hawkeye-sony-first-luma-") as temporary:
        root = Path(temporary)
        picture_pixels = software_pixels(args.clip, ffmpeg, root / "ffmpeg.log")
        vectors = root / "luma.hex"
        with vectors.open("w") as output:
            for dc_block, ac_block in zip(dc["blocks"], ac, strict=True):
                keys = ("au", "first_mb", "mb_qpy")
                if any(dc_block[key] != ac_block[key] for key in keys) or dc_block["mb_type"] not in (19, 23):
                    raise ValueError("the DC and AC blocks must identify the same Intra16 DC-mode macroblock")
                au, address, qp = (dc_block[key] for key in keys)
                mb_y, mb_x = divmod(address, WIDTH // 16)
                if mb_x:
                    raise ValueError("expected the first macroblock of a row-aligned slice")
                pts = manifest["packets"][au]["pts"]
                expected = picture_pixels[pts][mb_y]
                total.update(expected)
                dc_raster, ac_raster = [0] * 16, [0] * 16
                for raster, level in zip(scan, dc_block["levels_scan"], strict=True):
                    dc_raster[raster] = level
                for raster, level in zip(scan[1:], ac_block["levels_ac_scan"], strict=True):
                    ac_raster[raster] = level
                lines = (f"{qp:02x}", pack(weights[dc_block["pps_id"]], 8), pack(dc_raster, 16),
                         pack(ac_raster, 16), pack(expected, 8))
                print(*lines, file=output)
        simulate("avc_uhd_i16_first_luma", root, args, f"+VECTORS={vectors}",
                 sources=("avc_uhd_dc_transform.sv", "avc_uhd_inverse_scale.sv", "avc_uhd_reconstruct_block.sv"))
        report = {"scope": "First 4×4 luma pixels of the original Sony Intra16 slice starts matched by native PTS",
                  "physical_hardware": False, "stock_ffmpeg_i_pictures": len(picture_pixels), "blocks": len(ac),
                  "matched_luma_pixels": 16 * len(ac), "stock_ffmpeg_luma_sha256": total.hexdigest(),
                  "original_clip_sha256": manifest["source_sha256"], "ffmpeg_sha256": digest(Path(ffmpeg)),
                  "packet_manifest_sha256": digest(args.manifest),
                  "dc_source_sha256": digest(args.dc), "ac_source_sha256": digest(args.ac)}
        serialized = json.dumps(report, indent=2) + "\n"
        if args.receipt:
            args.receipt.write_text(serialized)
        print(serialized, end="")


if __name__ == "__main__":
    main()
