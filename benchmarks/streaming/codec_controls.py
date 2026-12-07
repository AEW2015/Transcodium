"""Generate and independently decode software controls for the codec format survey."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import tempfile
import time


FPS = 30
# Storage bytes per pixel as an exact rational for the normalized raw planes.
PIXEL_BYTES = {"rgb24": (3, 1), "rgba": (4, 1), "gray": (1, 1),
               "yuv420p": (3, 2), "yuvj420p": (3, 2), "yuv422p": (2, 1),
               "yuv420p10le": (3, 1), "yuv422p10le": (4, 1)}


@dataclass(frozen=True)
class Profile:
    name: str
    encoder: str
    pix_fmt: str = "yuv420p"
    suffix: str = "mkv"
    options: tuple = ()
    size: tuple = (352, 288)
    sequence: bool = False
    exact: bool = False


PROFILES = (
    Profile("jpeg", "mjpeg", "yuvj420p", "jpg", ("-q:v", "4"), sequence=True),
    Profile("mjpeg", "mjpeg", "yuvj420p", "avi", ("-q:v", "4")),
    Profile("jpeg-ls", "jpegls", "rgb24", "jls", sequence=True, exact=True),
    Profile("jpeg2000", "libopenjpeg", "rgb24", "jp2", ("-compression_level", "0"),
            sequence=True, exact=True),
    Profile("motion-jpeg2000", "jpeg2000", "yuv420p", "mov",
            ("-q:v", "5", "-tag:v", "mjp2", "-brand", "mjp2")),
    Profile("jpeg-xs", "svt-jpeg-xs", "yuv422p", "jxs"),
    Profile("jpeg-xl", "libjxl", "rgb24", "jxl", ("-distance", "0", "-effort", "3"),
            sequence=True, exact=True),
    Profile("jpeg-xl-lossy", "libjxl", "rgb24", "jxl", ("-distance", "1.5", "-effort", "3"),
            sequence=True),
    Profile("png", "png", "rgb24", "png", sequence=True, exact=True),
    Profile("webp", "libwebp", "yuv420p", "webp", ("-quality", "75"), sequence=True),
    Profile("webp-lossless", "libwebp", "rgba", "webp", ("-lossless", "1", "-compression_level", "3"),
            sequence=True, exact=True),
    Profile("qoi", "qoi", "rgb24", "qoi", sequence=True, exact=True),
    Profile("prores", "prores_ks", "yuv422p10le", "mov", ("-profile:v", "standard")),
    Profile("dnxhd", "dnxhd", "yuv422p", "mov", ("-b:v", "145M"), size=(1920, 1080)),
    Profile("dnxhr", "dnxhd", "yuv422p", "mov", ("-profile:v", "dnxhr_hq")),
    Profile("cineform", "cfhd", "yuv422p10le", "mov"),
    Profile("ffv1", "ffv1", options=("-level", "3", "-slicecrc", "1"), exact=True),
    Profile("huffyuv", "huffyuv", "yuv422p", "avi", exact=True),
    Profile("ut-video", "utvideo", "yuv422p", "avi", exact=True),
    Profile("vc2", "vc2", "yuv422p10le", "mkv", ("-b:v", "16M", "-strict", "experimental")),
    Profile("mpeg1", "mpeg1video", "yuv420p", "m1v", ("-q:v", "5", "-g", "12")),
    Profile("mpeg2", "mpeg2video", "yuv420p", "m2v", ("-q:v", "5", "-g", "12")),
    Profile("mpeg4-part2", "mpeg4", options=("-q:v", "5", "-g", "12")),
    Profile("h263", "h263", "yuv420p", "263", ("-q:v", "5", "-f", "h263")),
    Profile("h264", "libx264", options=("-preset", "veryfast", "-crf", "24", "-g", "12")),
    Profile("h265", "libx265", options=("-preset", "fast", "-crf", "28",
                                       "-x265-params", "pools=none:frame-threads=1:log-level=error")),
    Profile("h266", "libvvenc", "yuv420p10le", "266", ("-preset", "faster", "-qp", "32", "-f", "vvc")),
    Profile("vp8", "libvpx", options=("-deadline", "realtime", "-cpu-used", "6", "-b:v", "750k")),
    Profile("vp9", "libvpx-vp9", options=("-deadline", "realtime", "-cpu-used", "6",
                                       "-crf", "32", "-b:v", "0")),
    Profile("av1", "libaom-av1", options=("-cpu-used", "8", "-lag-in-frames", "0",
                                        "-crf", "32", "-b:v", "0")),
    Profile("vc1", "", suffix="vc1"),
    Profile("lcevc", "", suffix="mp4"),
)


def check(command, *, cwd=None):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, errors="replace",
                            timeout=180)
    if result.returncode:
        tail = " | ".join(result.stderr.strip().splitlines()[-6:])
        raise RuntimeError(f"{Path(command[0]).name} exited {result.returncode}: {tail}")
    return result.stdout


def ffmpeg(binary):
    return [binary, "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-y",
            "-filter_threads", "1", "-filter_complex_threads", "1"]


def raw_input(profile, path):
    width, height = profile.size
    return ["-f", "rawvideo", "-pixel_format", profile.pix_fmt,
            "-video_size", f"{width}x{height}", "-framerate", str(FPS), "-i", str(path)]


def file_sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fixture(args, directory, profile, lane):
    width, height = profile.size
    path = directory / f"{width}x{height}-{profile.pix_fmt}-{lane}.raw"
    if not path.exists():
        hue = (0, 47, 113, 181)[lane]
        check(ffmpeg(args.ffmpeg) + [
            "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate={FPS}",
            "-vf", f"hue=h={hue},format={profile.pix_fmt}", "-frames:v", str(args.frames),
            "-c:v", "rawvideo", "-threads:v", "1", "-f", "rawvideo", str(path)])
    return path


def image_input(pattern):
    return ["-f", "image2", "-framerate", str(FPS), "-start_number", "1", "-i", str(pattern)]


def timed(command):
    start = time.perf_counter()
    check(command)
    return time.perf_counter() - start


def nearest_rank(values, fraction):
    return sorted(values)[math.ceil(len(values) * fraction) - 1]


def score(args, profile, reference, decoded, directory, exact):
    # FFmpeg accepts packed RGB inputs for decoding. Split those same samples into
    # planes for metrics so no color matrix enters the comparison.
    if exact:
        return {"exact": True, "psnr_db_pooled": "+inf", "psnr_db_p05": "+inf", "ssim_mean": 1.0}
    metrics = (
        "[0:v]split=2[a][b];[1:v]split=2[c][d];"
        "[a][c]psnr=stats_file=psnr.log[p];[b][d]ssim=stats_file=ssim.log[s]"
    )
    check(ffmpeg(args.ffmpeg) + raw_input(profile, decoded) + raw_input(profile, reference) +
          ["-filter_complex", metrics, "-map", "[p]", "-map", "[s]", "-f", "null", "-"],
          cwd=directory)
    def read_log(name):
        return [dict(cell.split(":", 1) for cell in line.split() if ":" in cell)
                for line in (directory / name).read_text(encoding="ascii").splitlines()]
    psnr, ssim = read_log("psnr.log"), read_log("ssim.log")
    if len(psnr) != args.frames or len(ssim) != args.frames:
        raise ValueError("quality score frame count differs from decoded frame count")
    depth = 10 if "10le" in profile.pix_fmt else 8
    def psnr_db(mse):
        return round(10 * math.log10(((1 << depth) - 1) ** 2 / mse), 4) if mse else "+inf"
    # FFmpeg's reported MSE is rounded to two decimals. Aggregate before taking
    # the logarithm so exact chroma or a repeated exact frame can coexist with error.
    mse = statistics.mean(float(row["mse_avg"]) for row in psnr)
    p05 = nearest_rank([float(row["psnr_avg"]) for row in psnr], 0.05)
    return {"exact": False, "psnr_db_pooled": psnr_db(mse),
            "psnr_db_p05": "+inf" if math.isinf(p05) else p05,
            "ssim_mean": round(statistics.mean(float(row["All"]) for row in ssim), 6)}


def encode_decode(args, profile, lane, reference, directory):
    width, height = profile.size
    directory.mkdir()
    compressed = directory / (("frame%06d." if profile.sequence else "stream.") + profile.suffix)
    decoded = directory / "decoded.raw"
    if profile.name == "jpeg-xs":
        common = ["--lp", "1"]
        encode = [args.jpeg_xs_encoder, "-i", str(reference), "-b", str(compressed),
                  "-w", str(width), "-h", str(height), "--input-depth", "8",
                  "--colour-format", "yuv422", "--bpp", "4", "-n", str(args.frames), *common]
        decode = [args.jpeg_xs_decoder, "-i", str(compressed), "-o", str(decoded),
                  "-n", str(args.frames), *common]
    else:
        encode = ffmpeg(args.ffmpeg) + raw_input(profile, reference) + [
            "-an", "-map", "0:v:0", "-threads:v", "1", "-c:v", profile.encoder,
            "-pix_fmt", profile.pix_fmt, *profile.options]
        if profile.sequence:
            encode += ["-f", "image2", "-start_number", "1"]
        encode += [str(compressed)]
        input_options = image_input(compressed) if profile.sequence else ["-i", str(compressed)]
        decode = ffmpeg(args.ffmpeg) + ["-threads:v", "1"] + input_options + [
            "-an", "-map", "0:v:0", "-pix_fmt", profile.pix_fmt, "-threads:v", "1",
            "-fps_mode", "passthrough", "-c:v", "rawvideo", "-f", "rawvideo", str(decoded)]
    encoded_time = timed(encode)
    decoded_time = timed(decode)
    numerator, denominator = PIXEL_BYTES[profile.pix_fmt]
    raw_size = width * height * numerator // denominator
    if decoded.stat().st_size != raw_size * args.frames:
        raise ValueError(f"decoded {decoded.stat().st_size} bytes instead of {raw_size * args.frames}")
    artifacts = sorted(directory.glob(f"frame*.{profile.suffix}")) if profile.sequence else [compressed]
    if profile.sequence and len(artifacts) != args.frames:
        raise ValueError(f"encoder wrote {len(artifacts)} stills")
    total_bytes = sum(path.stat().st_size for path in artifacts)
    input_hash = file_sha256(reference)
    decoded_hash = file_sha256(decoded)
    exact = input_hash == decoded_hash
    if profile.exact and not exact:
        raise ValueError("lossless profile changed the normalized source samples")
    result = {"lane": lane, "frames": args.frames, "compressed_bytes": total_bytes,
              "file_bitrate_bps_at_30_fps": total_bytes * 8 * FPS / args.frames,
              "encode_wall_seconds": round(encoded_time, 6), "decode_wall_seconds": round(decoded_time, 6),
              "encode_fps": round(args.frames / encoded_time, 3),
              "decode_fps": round(args.frames / decoded_time, 3),
              "source_sha256": input_hash, "decoded_sha256": decoded_hash}
    return reference, decoded, directory, exact, result


def timing_summary(cases, group_rate, lane_fields):
    result = cases[0]
    result["wall_seconds"] = round(statistics.median(case["wall_seconds"] for case in cases), 6)
    rates = [case[group_rate] for case in cases]
    result[group_rate] = round(statistics.median(rates), 3)
    result[f"{group_rate}_trials"] = rates
    for lane, summary in enumerate(result["lanes"]):
        for name in lane_fields:
            values = [case["lanes"][lane][name] for case in cases]
            summary[name] = round(statistics.median(values), 6 if name.endswith("seconds") else 3)
    return result


def run_group(args, repo, references, profile, lanes):
    inputs = [fixture(args, references, profile, lane) for lane in range(lanes)]
    trials = []
    for repetition in range(args.repetitions):
        with tempfile.TemporaryDirectory(prefix=f"{profile.name}-{lanes}-", dir=repo) as run:
            directory = Path(run)
            start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=lanes) as pool:
                jobs = [pool.submit(encode_decode, args, profile, lane, path,
                                    directory / str(lane)) for lane, path in enumerate(inputs)]
                output = [job.result() for job in jobs]
            elapsed = time.perf_counter() - start
            cases = []
            for lane, (reference, decoded, work, exact, stats) in enumerate(output):
                if repetition == 0:
                    stats["quality"] = score(args, profile, reference, decoded, work, exact)
                elif stats["decoded_sha256"] != trials[0]["lanes"][lane]["decoded_sha256"]:
                    raise ValueError(f"decoded samples changed on trial {repetition + 1}, lane {lane}")
                cases.append(stats)
            trials.append({"streams": lanes, "wall_seconds": round(elapsed, 6),
                           "aggregate_roundtrip_fps": round(args.frames * lanes / elapsed, 3),
                           "lanes": cases})
    return timing_summary(trials, "aggregate_roundtrip_fps",
                          ("encode_wall_seconds", "decode_wall_seconds", "encode_fps", "decode_fps"))


def decode_vc1(args, lane):
    path = args.vc1_input[lane].resolve()
    start = time.perf_counter()
    text = check(ffmpeg(args.ffmpeg) + [
        "-threads:v", "1", "-c:v", "vc1", "-i", str(path), "-an", "-map", "0:v:0",
        "-frames:v", str(args.frames), "-fps_mode", "passthrough", "-threads:v", "1",
        "-f", "framehash", "-"])
    elapsed = time.perf_counter() - start
    rows = [line.split(",") for line in text.splitlines() if line and not line.startswith("#")]
    size = re.search(r"^#dimensions 0: (\d+)x(\d+)$", text, re.M)
    if len(rows) != args.frames or not size:
        raise ValueError(f"{path.name}: wanted {args.frames} decoded frames, got {len(rows)}")
    return {"lane": lane, "fixture": path.name, "source_sha256": file_sha256(path),
            "size": list(map(int, size.groups())), "frames": len(rows),
            "decode_wall_seconds": round(elapsed, 6), "decode_fps": round(len(rows) / elapsed, 3),
            "decoded_frame_sha256": [row[-1].strip() for row in rows]}


def vc1_trial(args, lanes, verified):
    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=lanes) as pool:
        results = list(pool.map(lambda lane: decode_vc1(args, lane), range(lanes)))
    elapsed = time.perf_counter() - start
    for row in results:
        hashes = row["decoded_frame_sha256"]
        if verified.setdefault(row["lane"], hashes) != hashes:
            raise ValueError(f"{row['fixture']}: decoded frame hashes changed under concurrency")
    return {"streams": lanes, "wall_seconds": round(elapsed, 6),
            "aggregate_decode_fps": round(args.frames * lanes / elapsed, 3), "lanes": results}


def binary_record(binary):
    path = Path(shutil.which(binary) or binary)
    return {"name": path.name, "sha256": file_sha256(path)}


def availability(args, encoders, profile):
    if profile.name == "vc1":
        if len(args.vc1_input) < max(args.streams):
            return "Supply one external VC-1 Advanced Profile vector per concurrent lane for decode."
        return None
    if profile.name == "lcevc":
        return "Requires an enhancement-aware decoder and a fixture that identifies its base and enhancement layers."
    if profile.name == "jpeg-xs":
        if not args.jpeg_xs_encoder or not args.jpeg_xs_decoder:
            return "Requires the SVT-JPEG-XS encoder and decoder applications."
        return None
    if profile.encoder not in encoders:
        return f"The selected FFmpeg does not provide {profile.encoder}."
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--jpeg-xs-encoder")
    parser.add_argument("--jpeg-xs-decoder")
    parser.add_argument("--vc1-input", type=Path, action="append", default=[],
                        help="external VC-1 Advanced Profile stream, one per lane")
    parser.add_argument("--frames", type=int, default=12)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--streams", type=int, nargs="+", choices=(1, 2, 4), default=[1, 2, 4])
    parser.add_argument("--format", action="append", choices=[p.name for p in PROFILES],
                        help="measure only specified profile(s)")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.frames < 2 or args.repetitions < 1 or len(args.streams) != len(set(args.streams)):
        parser.error("use at least two frames, one or more repetitions, and distinct stream counts")
    encoders = set(re.findall(r"^ V[.A-Z]{5}\s+(\S+)",
                              check([args.ffmpeg, "-hide_banner", "-encoders"]), re.M))
    version = check([args.ffmpeg, "-version"]).splitlines()[0]
    profiles = []
    with tempfile.TemporaryDirectory(prefix="transcodium-codec-controls-") as temporary:
        repo = Path(temporary)
        references = repo / "reference"
        references.mkdir()
        for profile in PROFILES:
            if args.format and profile.name not in args.format:
                continue
            result = {"name": profile.name, "encoder": profile.encoder, "size": profile.size,
                      "pixel_format": profile.pix_fmt, "extension": profile.suffix,
                      "image_sequence": profile.sequence, "encoder_options": profile.options}
            profiles.append(result)
            unavailable = availability(args, encoders, profile)
            if unavailable:
                result.update(status="unavailable", reason=unavailable)
                print(f"{profile.name}: {unavailable}", flush=True)
                continue
            result["runs"] = []
            verified = {}
            for count in args.streams:
                try:
                    if profile.name == "vc1":
                        runs = [vc1_trial(args, count, verified) for _ in range(args.repetitions)]
                        result["runs"].append(timing_summary(runs, "aggregate_decode_fps",
                                                              ("decode_wall_seconds", "decode_fps")))
                    else:
                        result["runs"].append(run_group(args, repo, references, profile, count))
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                    result.update(status="failed", reason=str(error))
                    print(f"{profile.name}: {error}", flush=True)
                    break
            else:
                result["status"] = "decode-only" if profile.name == "vc1" else "measured"
                print(f"{profile.name}: measured stream counts {args.streams}", flush=True)
    args.output.write_text(json.dumps({
        "schema_version": 1, "measurement": "host software controls", "ffmpeg": version,
        "binaries": {"ffmpeg": binary_record(args.ffmpeg),
                     **({"jpeg_xs_encoder": binary_record(args.jpeg_xs_encoder),
                         "jpeg_xs_decoder": binary_record(args.jpeg_xs_decoder)}
                        if args.jpeg_xs_encoder and args.jpeg_xs_decoder else {})},
        "host": {"system": platform.system(), "machine": platform.machine(), "processor": platform.processor()},
        "source": "FFmpeg testsrc2 with lane-specific hue; normalized before encoding",
        "timing": "median unpaced wall clock including process and file I/O, before quality scoring",
        "frames_per_stream": args.frames, "assumed_playback_fps": FPS, "repetitions": args.repetitions,
        "profiles": profiles,
    }, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return int(any(profile["status"] == "failed" for profile in profiles))


if __name__ == "__main__":
    raise SystemExit(main())
