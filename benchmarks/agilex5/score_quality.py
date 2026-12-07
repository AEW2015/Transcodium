"""Score the archived Agilex 5 HEVC-to-AV1 capture against its scaled source."""

import argparse
import json
import math
from pathlib import Path
import statistics
import subprocess
import tempfile

from verify import check, verify_decode, verify_fixture


def scale_i420(picture, destination):
    """Match the rounded 2×2 box filter used by the capture loadout."""
    view = memoryview(picture)
    offset = 0
    for width, height in ((3840, 2160), (1920, 1080), (1920, 1080)):
        for row in range(0, height, 2):
            start = offset + row * width
            top = view[start:start + width]
            bottom = view[start + width:start + 2 * width]
            destination.write(bytes((a + b + c + d + 2) >> 2 for a, b, c, d in
                                    zip(top[::2], top[1::2], bottom[::2], bottom[1::2])))
        offset += width * height


def metric_log(path, keys):
    frames = []
    for line in path.read_text(encoding="ascii").splitlines():
        fields = dict(word.split(":", 1) for word in line.split() if ":" in word)
        check(int(fields["n"]), len(frames) + 1, "metric log frame index")
        frames.append({k: float(fields[k]) for k in keys})
    return frames


def summary(values):
    values = sorted(values)
    return {"mean": round(statistics.mean(values), 6),
            "p05": values[math.ceil(len(values) * 0.05) - 1], "min": values[0]}


def db_value(value):
    return "+inf" if value == math.inf else round(value, 6)


def psnr_summary(frames, plane):
    values = sorted(float(row["psnr_db"][plane]) for row in frames)
    mse = statistics.mean(row["mse"][plane] for row in frames)
    return {"pooled": db_value(10 * math.log10(255 ** 2 / mse) if mse else math.inf),
            "p05": db_value(values[math.ceil(len(values) * 0.05) - 1]), "min": db_value(values[0])}


def score(ffmpeg, directory):
    video = ["-f", "rawvideo", "-pixel_format", "yuv420p",
             "-video_size", "1920x1080", "-framerate", "30"]
    filters = (
        "[0:v]split=3[dp][ds][dv];[1:v]split=3[rp][rs][rv];"
        "[dp][rp]psnr=stats_file=psnr.log[p];[ds][rs]ssim=stats_file=ssim.log[s];"
        "[dv][rv]libvmaf=model=version=vmaf_v0.6.1:n_threads=2:log_fmt=json:log_path=vmaf.json[v]"
    )
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-xerror",
                    *video, "-i", "capture.i420", *video, "-i", "reference.i420",
                    "-filter_complex", filters, "-map", "[p]", "-map", "[s]", "-map", "[v]",
                    "-f", "null", "-"], cwd=directory, check=True)
    plane_fields = {"y": "y", "cb": "u", "cr": "v", "all": "avg"}
    psnr = metric_log(directory / "psnr.log", tuple(f"{metric}_{plane}"
                      for metric in ("psnr", "mse") for plane in plane_fields.values()))
    ssim = metric_log(directory / "ssim.log", ("Y", "U", "V", "All"))
    vmaf = json.loads((directory / "vmaf.json").read_text(encoding="utf-8"))
    rows = []
    for index, (p, s, v) in enumerate(zip(psnr, ssim, vmaf["frames"], strict=True)):
        check(v["frameNum"], index, "VMAF log frame index")
        rows.append({"index": index, "gop": index // 3,
                     "psnr_db": {plane: db_value(p[f"psnr_{suffix}"])
                                 for plane, suffix in plane_fields.items()},
                     "mse": {plane: p[f"mse_{suffix}"] for plane, suffix in plane_fields.items()},
                     "ssim": dict(zip(("y", "cb", "cr", "all"), s.values())),
                     "vmaf": v["metrics"]["vmaf"]})
    return rows, vmaf["version"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg with dav1d, libaom and libvmaf")
    parser.add_argument("--output", type=Path, required=True, help="path for the JSON score report")
    args = parser.parse_args()
    source, capture, manifest = verify_fixture()
    with tempfile.TemporaryDirectory(prefix="agilex5-quality-") as temp:
        directory = Path(temp)
        with (directory / "reference.i420").open("wb") as reference:
            verify_decode(args.ffmpeg, source, "hevc", manifest,
                          lambda picture: scale_i420(picture, reference))
        with (directory / "capture.i420").open("wb") as decoded:
            verify_decode(args.ffmpeg, capture, "libdav1d", manifest, decoded.write)
        verify_decode(args.ffmpeg, capture, "libaom-av1", manifest)
        frames, vmaf_version = score(args.ffmpeg, directory)
    check(len(frames), len(manifest["frames"]), "scored frame count")
    planes = ("y", "cb", "cr", "all")
    metrics = {
        "psnr_db": {plane: psnr_summary(frames, plane) for plane in planes},
        "ssim": {plane: summary([row["ssim"][plane] for row in frames]) for plane in planes},
        "vmaf": summary([row["vmaf"] for row in frames]),
    }
    report = {
        "route": "archived Agilex 5 HEVC to AV1 capture",
        "source_sha256": manifest["input_sha256"], "capture_sha256": manifest["board_output_sha256"],
        "verified_decoded_sha256": manifest["output_i420_sha256"],
        "reference": "stock-decoded UHD HEVC, per-plane rounded 2x2 box scaled to 1080p I420",
        "content": "synthetic fixture, five three-frame GOPs",
        "assumed_playback_fps": 30, "encoded_bytes": capture.stat().st_size,
        "elementary_bitrate_bps": capture.stat().st_size * 8 * 30 // len(frames),
        "tools": {
            "ffmpeg": subprocess.check_output([args.ffmpeg, "-version"], text=True).splitlines()[0],
            "libvmaf": vmaf_version, "vmaf_model": "vmaf_v0.6.1",
        },
        "summary": metrics, "frames": frames,
    }
    args.output.write_text(json.dumps(report, allow_nan=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
