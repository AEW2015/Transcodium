"""Compare inter-frame software controls using achieved coded-packet rates and aligned quality."""

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import statistics
import tempfile

from codec_controls import binary_record, check, ffmpeg, file_sha256, nearest_rank, timed


WIDTH, HEIGHT, FPS = 960, 540, 30
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2
TOLERANCE = 0.05
VMAF = "vmaf_v0.6.1"


@dataclass(frozen=True)
class Profile:
    name: str
    codec: str
    extension: str
    options: tuple


PROFILES = (
    Profile("h264", "libx264", "264", ("-preset", "veryfast", "-bf", "2", "-f", "h264")),
    Profile("h265", "libx265", "265", ("-preset", "fast", "-x265-params",
                                      "pools=none:frame-threads=1:log-level=error", "-f", "hevc")),
    Profile("h266", "libvvenc", "266", ("-preset", "faster", "-pix_fmt", "yuv420p10le", "-f", "vvc")),
    Profile("vp8", "libvpx", "ivf", ("-deadline", "good", "-cpu-used", "4", "-lag-in-frames", "0")),
    Profile("vp9", "libvpx-vp9", "ivf", ("-deadline", "good", "-cpu-used", "4", "-lag-in-frames", "0")),
    Profile("av1", "libaom-av1", "ivf", ("-cpu-used", "7", "-lag-in-frames", "0")),
    Profile("mpeg2", "mpeg2video", "m2v", ("-bf", "2", "-f", "mpeg2video")),
    Profile("mpeg4-part2", "mpeg4", "m4v", ("-bf", "2", "-f", "m4v")),
)


def raw(path):
    return ["-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{WIDTH}x{HEIGHT}",
            "-framerate", str(FPS), "-i", str(path)]


def make_source(args, directory):
    motion = directory / "motion.yuv"
    texture = directory / "texture.yuv"
    source = directory / "source.yuv"
    common = ["-frames:v", str(args.frames_per_scene), "-threads:v", "1", "-pix_fmt", "yuv420p",
              "-c:v", "rawvideo", "-f", "rawvideo"]
    check(ffmpeg(args.ffmpeg) + ["-f", "lavfi", "-i", f"testsrc2=size={WIDTH}x{HEIGHT}:rate={FPS}",
                                *common, str(motion)])
    check(ffmpeg(args.ffmpeg) + ["-f", "lavfi", "-i", f"testsrc2=size={WIDTH}x{HEIGHT}:rate={FPS}",
                                "-vf", "hue=h=67,hflip,noise=alls=14:allf=t+u:all_seed=4613",
                                *common, str(texture)])
    frames = args.frames_per_scene
    if motion.stat().st_size != frames * FRAME_BYTES or texture.stat().st_size != frames * FRAME_BYTES:
        raise ValueError("source generator returned the wrong raster length")
    with source.open("wb") as output:
        for path in (motion, texture):
            with path.open("rb") as scene:
                while block := scene.read(1024 * 1024):
                    output.write(block)
    return source, [{"name": "motion", "first_frame": 0, "frames": frames, "sha256": file_sha256(motion)},
                    {"name": "motion_and_seeded_texture", "first_frame": frames, "frames": frames,
                     "sha256": file_sha256(texture)}]


def packet_bytes(args, encoded, frames):
    output = check([args.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_packets",
                    "-show_entries", "packet=size", "-of", "json", str(encoded)])
    packets = json.loads(output)["packets"]
    if len(packets) != frames:
        raise ValueError(f"{encoded.name}: {len(packets)} coded video packets for {frames} frames")
    return sum(int(packet["size"]) for packet in packets)


def bracket_rate(args, profile, source, directory, target, frames):
    requested = target
    history, candidates = [], []
    past = set()
    for attempt in range(args.rate_attempts):
        if requested in past:
            break
        past.add(requested)
        encoded = directory / f"attempt-{attempt}.{profile.extension}"
        seconds = timed(ffmpeg(args.ffmpeg) + raw(source) + [
            "-an", "-frames:v", str(frames), "-threads:v", "1", "-g", str(args.frames_per_scene),
            "-c:v", profile.codec, "-b:v", str(requested), *profile.options, str(encoded)])
        payload = packet_bytes(args, encoded, frames)
        actual = 8 * payload * FPS / frames
        error = abs(actual / target - 1)
        row = {"requested_bps": requested, "achieved_bps": round(actual, 3), "coded_payload_bytes": payload,
               "encode_fps": round(frames / seconds, 3), "encode_wall_seconds": round(seconds, 6)}
        history.append(row)
        candidates.append((error, row, encoded))
        if error <= TOLERANCE:
            break
        requested = round(min(20_000_000, max(30_000, requested * (target / actual) ** 0.85)) / 1000) * 1000
    error, chosen, path = min(candidates, key=lambda item: item[0])
    return {"status": "within_tolerance" if error <= TOLERANCE else "outside_tolerance",
            "target_bps": target, "relative_rate_error": round(error, 6), "attempts": history, **chosen}, path


def log_rows(path):
    return [dict(item.split(":", 1) for item in line.split() if ":" in item)
            for line in path.read_text(encoding="ascii").splitlines()]


def quality(args, directory, encoded, source, scenes):
    frames = sum(scene["frames"] for scene in scenes)
    decoded = directory / "decoded.yuv"
    seconds = timed(ffmpeg(args.ffmpeg) + ["-threads:v", "1", "-i", str(encoded), "-an", "-threads:v", "1",
                                           "-c:v", "rawvideo", "-pix_fmt", "yuv420p", "-fps_mode", "passthrough",
                                           "-f", "rawvideo", str(decoded)])
    if decoded.stat().st_size != FRAME_BYTES * frames:
        raise ValueError("decoded frame count does not match source")
    graph = ("[0:v]split=3[pd][sd][vd];[1:v]split=3[pr][sr][vr];"
             "[pd][pr]psnr=stats_file=psnr.log[p];[sd][sr]ssim=stats_file=ssim.log[s];"
             "[vd]scale=1920:1080:flags=bicubic[a];[vr]scale=1920:1080:flags=bicubic[b];"
             f"[a][b]libvmaf=model=version={VMAF}:n_threads=2:log_fmt=json:log_path=vmaf.json[v]")
    check(ffmpeg(args.ffmpeg) + raw(decoded) + raw(source) + ["-filter_complex", graph,
          "-map", "[p]", "-map", "[s]", "-map", "[v]", "-f", "null", "-"], cwd=directory)
    psnr = log_rows(directory / "psnr.log")
    ssim = log_rows(directory / "ssim.log")
    vmaf = json.loads((directory / "vmaf.json").read_text(encoding="utf-8"))
    per_frame = []
    for index, (p, s, v) in enumerate(zip(psnr, ssim, vmaf["frames"], strict=True)):
        if int(p["n"]) != index + 1 or int(s["n"]) != index + 1 or v["frameNum"] != index:
            raise ValueError("quality log frame positions differ")
        value = float(p["psnr_avg"])
        per_frame.append({"frame": index, "psnr_db": "+inf" if math.isinf(value) else value,
                          "ssim": float(s["All"]), "vmaf": v["metrics"]["vmaf"]})
    if len(per_frame) != frames:
        raise ValueError("incomplete quality log")

    def summarize(first, count):
        scores = per_frame[first:first+count]
        areas = psnr[first:first+count]
        norms = {plane: statistics.mean(float(row[f"mse_{plane}"]) for row in areas)
                 for plane in ("avg", "y", "u", "v")}
        def psnr_db(mse):
            return round(10 * math.log10(255**2 / mse), 4) if mse else "+inf"
        fifth_psnr = nearest_rank([float(row["psnr_db"]) for row in scores], 0.05)
        return {"frames": count, "psnr_db_pooled": {plane: psnr_db(mse) for plane, mse in norms.items()},
                "psnr_db_p05": "+inf" if math.isinf(fifth_psnr) else fifth_psnr,
                "ssim_mean": round(statistics.mean(row["ssim"] for row in scores), 6),
                "vmaf_mean": round(statistics.mean(row["vmaf"] for row in scores), 4),
                "vmaf_p05": round(nearest_rank([row["vmaf"] for row in scores], 0.05), 4)}

    return {"decode_fps": round(frames / seconds, 3), "decode_wall_seconds": round(seconds, 6),
            "decoded_sha256": file_sha256(decoded), "libvmaf_version": vmaf["version"],
            "pooled": summarize(0, frames),
            "scenes": {scene["name"]: summarize(scene["first_frame"], scene["frames"]) for scene in scenes},
            "per_frame": per_frame}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--frames-per-scene", type=int, default=48)
    parser.add_argument("--rate-attempts", type=int, default=5)
    parser.add_argument("--target-kbps", type=int, nargs="+", default=[450, 900, 1800])
    parser.add_argument("--format", action="append", choices=[profile.name for profile in PROFILES])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.frames_per_scene < 12 or args.rate_attempts < 1 or min(args.target_kbps) <= 0:
        parser.error("use at least 12 frames per scene and positive rates and attempts")
    results = []
    with tempfile.TemporaryDirectory(prefix="transcodium-matched-rate-") as temp:
        directory = Path(temp)
        source, scenes = make_source(args, directory)
        for profile in PROFILES:
            if args.format and profile.name not in args.format:
                continue
            for rate in args.target_kbps:
                work = directory / f"{profile.name}-{rate}"
                work.mkdir()
                result = {"format": profile.name, "encoder": profile.codec, "encoder_options": profile.options}
                try:
                    run, encoded = bracket_rate(args, profile, source, work, rate * 1000, 2 * args.frames_per_scene)
                    result.update(run, **quality(args, work, encoded, source, scenes))
                except (RuntimeError, OSError, ValueError) as error:
                    result.update(status="failed", target_bps=rate * 1000, error=str(error))
                results.append(result)
                print(profile.name, rate, result["status"], result.get("achieved_bps", result.get("error")), flush=True)
        report = {"schema_version": 1, "size": [WIDTH, HEIGHT], "fps": FPS, "comparison_pix_fmt": "yuv420p",
                  "relative_rate_tolerance": TOLERANCE, "rate_boundary": "compressed video packet bytes",
                  "vmaf_model": VMAF, "vmaf_size": [1920, 1080], "vmaf_scale": "bicubic",
                  "source_sha256": file_sha256(source), "scenes": scenes, "results": results,
                  "tools": {"ffmpeg": check([args.ffmpeg, "-version"]).splitlines()[0],
                            "ffprobe": check([args.ffprobe, "-version"]).splitlines()[0],
                            "ffmpeg_binary": binary_record(args.ffmpeg)},
                  "runner_sha256": file_sha256(Path(__file__))}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return int(any(result["status"] == "failed" for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
