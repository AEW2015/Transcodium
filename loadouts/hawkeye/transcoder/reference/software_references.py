#!/usr/bin/env python3
"""Produce 1080p software references from the three compressed input formats."""

import argparse
from fractions import Fraction
from hashlib import file_digest, sha256
import json
from math import log10
from pathlib import Path
import re
import shutil
import subprocess

import numpy as np

UHD_WIDTH, UHD_HEIGHT, PICTURES = 3840, 2160, 6
HD_WIDTH, HD_HEIGHT, RATE = 1920, 1080, 30
PLANES = ("y", "u", "v")
CODEC_NAMES = {"prores": "prores", "avc": "h264", "hevc": "hevc", "av1": "av1"}
PROFILES = {"prores": "Standard", "avc": "Constrained Baseline", "hevc": "Main", "av1": "Main"}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def build_probe(out):
    source = Path(__file__).with_name("probe_video.c").resolve()
    binary = out / "probe_video"
    packages = ["libavformat", "libavcodec", "libavutil"]
    flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", *packages], text=True)
    command = ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(source), "-o", str(binary), *flags.split()]
    subprocess.run(command, check=True)
    version = subprocess.check_output(["pkg-config", "--modversion", *packages], text=True)
    return binary, dict(zip(packages, version.splitlines(), strict=True)), command


def score(first, second):
    sizes = [HD_WIDTH * HD_HEIGHT, HD_WIDTH * HD_HEIGHT // 4, HD_WIDTH * HD_HEIGHT // 4]
    squared = [0, 0, 0]
    per_frame = []
    with first.open("rb") as source, second.open("rb") as decoded:
        for _ in range(PICTURES):
            hashes = []
            for plane, size in enumerate(sizes):
                reference, found = source.read(size), decoded.read(size)
                if len(reference) != size or len(found) != size:
                    raise ValueError("A decoded picture ended before all three visible planes")
                diff = np.frombuffer(reference, dtype=np.uint8).astype(np.int32) - np.frombuffer(found, dtype=np.uint8)
                squared[plane] += int(np.sum(diff * diff, dtype=np.int64))
                hashes.append(sha256(found).hexdigest())
            per_frame.append(dict(zip(PLANES, hashes, strict=True)))
        if source.read(1) or decoded.read(1):
            raise ValueError("Unexpected trailing picture data")
    psnr = [10 * log10(255**2 * size * PICTURES / error) if error else None
            for size, error in zip(sizes, squared, strict=True)]
    return {"decoded_plane_sha256": per_frame, "psnr_yuv_db": psnr}


class MediaTools:
    def __init__(self, path, output, qp, ffprobe):
        self.path, self.output, self.qp = path, output, qp
        self.commands = {}
        if ffprobe:
            self.probe_path = ffprobe
            self.probe_args = ["-v", "error", "-select_streams", "v:0", "-show_streams", "-show_packets",
                               "-of", "json"]
            self.probe_version = self.execute("probe-version", [ffprobe, "-version"]).decode().splitlines()[0]
        else:
            self.probe_path, self.probe_version, command = build_probe(output)
            self.commands["build-probe"] = command
            self.probe_args = []

    def run(self, label, args, *, loglevel="error"):
        cmd = [str(self.path), "-nostdin", "-hide_banner", "-loglevel", loglevel, "-xerror", *map(str, args)]
        return self.execute(label, cmd)

    def execute(self, label, args):
        cmd = list(map(str, args))
        self.commands[label] = cmd
        with (self.output / f"{label}.log").open("wb") as log:
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=log, timeout=900)
        if result.returncode:
            raise RuntimeError(f"{label} failed, see {log.name}")
        return result.stdout

    def probe(self, path, codec, width, height, pixel_format, *, profile=None):
        label = f"probe-{path.stem}"
        result = json.loads(self.execute(label, [self.probe_path, *self.probe_args, path]))
        if len(result["streams"]) != 1:
            raise ValueError(f"{path} should have one video stream")
        stream = result["streams"][0]
        if (stream["codec_name"], stream.get("profile"), stream["width"], stream["height"], stream["pix_fmt"]) != (
                CODEC_NAMES[codec], profile or PROFILES[codec], width, height, pixel_format):
            raise ValueError(f"Unexpected video stream parameters for {path}: {stream}")
        if codec != "prores" and stream.get("level", -99) < 0:
            raise ValueError(f"No profile level reported for {path}")
        save_json(self.output / f"{label}-{codec}.json", result)
        return result

    def read_raw(self, path, width, height):
        return ["-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{width}x{height}",
                "-framerate", RATE, "-i", path]

    def decode(self, label, source, decoder, dest, pixel_format="yuv420p"):
        self.run(label, ["-threads", 1, "-cpuflags", 0, "-c:v", decoder, "-i", source, "-map", "0:v:0",
                         "-vf", "showinfo", "-frames:v", PICTURES, "-fps_mode", "passthrough",
                         "-pix_fmt", pixel_format, "-threads:v", 1, "-f", "rawvideo", dest], loglevel="info")
        log = (self.output / f"{label}.log").read_text()
        frames = re.findall(r"\bn:\s*\d+\s+pts:.*?\bi:(\S+)\s+iskey:\d+\s+type:(\S+)", log)
        if len(frames) < PICTURES or any(scan != "P" for scan, _ in frames[:PICTURES]):
            raise ValueError(f"{label} did not decode six progressive frames")
        return [frame_type for _, frame_type in frames[:PICTURES]]

    def encode(self, label, source, width, height, codec, gop, dest, *, avc_high=False, bframes=0):
        if codec == "avc":
            level = "5.1" if width == UHD_WIDTH else "4.1"
            profile = "high" if avc_high else "baseline"
            tune = ["-tune", "zerolatency"] if bframes == 0 else []
            settings = ["-c:v", "libx264", "-preset", "fast", *tune,
                        "-profile:v", profile, "-level:v", level,
                        "-qp", self.qp, "-x264-params",
                        f"cabac={int(avc_high)}:8x8dct={int(avc_high)}:ref=1:bframes={bframes}:b-adapt=0:"
                        f"keyint={gop}:min-keyint={gop}:scenecut=0:open-gop=0:aud=1:ipratio=1"]
        elif codec == "hevc":
            settings = ["-c:v", "libx265", "-preset", "fast", "-profile:v", "main", "-qp", self.qp,
                        "-x265-params", f"ref=1:bframes=0:keyint={gop}:min-keyint={gop}:scenecut=0:open-gop=0:"
                        "wpp=0:aud=1:pools=none:frame-threads=1:rc-lookahead=0:ipratio=1:aq-mode=0:cutree=0"]
        else:
            settings = ["-c:v", "libaom-av1", "-usage", "realtime", "-cpu-used", 8, "-lag-in-frames", 0,
                        "-g", gop, "-crf", self.qp, "-b:v", "0"]
        color_params = "setparams=field_mode=prog:range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
        self.run(label, [*self.read_raw(source, width, height), "-map", "0:v:0", "-frames:v", PICTURES, "-an",
                         "-vf", color_params,
                         "-threads:v", 1, "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709",
                         "-color_trc", "bt709", "-chroma_sample_location", "left",
                         *settings, "-video_track_timescale", 30000, dest])

    def check_mux(self, codec, path, gop):
        elementary = path.with_suffix({"avc": ".h264", "hevc": ".hevc", "av1": ".obu"}[codec])
        format_name = {"avc": "h264", "hevc": "hevc", "av1": "obu"}[codec]
        self.run(f"extract-{path.stem}", ["-i", path, "-map", "0:v:0", "-c", "copy", "-f", format_name, elementary])
        hevc_intra = codec == "hevc" and gop == 1
        self.check_headers(codec, elementary, hevc_intra=hevc_intra)
        probe = self.probe(path, codec, HD_WIDTH, HD_HEIGHT, "yuv420p", profile="Rext" if hevc_intra else None)
        stream = probe["streams"][0]
        for name, expected in {"color_range": "tv", "color_space": "bt709",
                               "color_transfer": "bt709", "color_primaries": "bt709"}.items():
            if stream.get(name) != expected:
                raise ValueError(f"Unexpected {name} in {path}: {stream.get(name)}")
        clocks, key_frames = check_timestamps(probe, gop, path)
        total = elementary.stat().st_size
        return elementary, {"file_sha256": digest(path), "elementary_sha256": digest(elementary), "bytes": total,
                "bitrate_bits_per_second": total * 8 * RATE / PICTURES,
                "stream": stream, "dts_pts_duration": clocks, "keyframes": key_frames, "gop": gop}

    def check_headers(self, codec, path, stream_input=False, *, hevc_intra=False, avc_cabac=False):
        label = f"headers-{path.stem}" + ("-input" if stream_input else "")
        self.run(label, ["-i", path, "-map", "0:v:0", "-c", "copy", "-bsf:v", "trace_headers",
                         "-f", "null", "-"], loglevel="info")
        headers = (self.output / f"{label}.log").read_text()
        markers = ["Sequence Parameter Set", "Picture Parameter Set"]
        if codec == "hevc":
            markers.append("Video Parameter Set")
        elif codec == "av1":
            markers = ["Sequence Header"]
        if any(tag not in headers for tag in markers):
            raise ValueError(f"Missing parameter set from {path}")
        if codec == "avc":
            entropy = int(avc_cabac)
            if not re.search(rf"entropy_coding_mode_flag\s+{entropy}\s+= {entropy}", headers):
                raise ValueError(f"Unexpected AVC entropy coding mode in {path}")
        if hevc_intra and not re.search(r"general_intra_constraint_flag\s+1\s+= 1", headers):
            raise ValueError(f"Expected HEVC Main Intra constraint in {path}")


def check_timestamps(probe, gop, path):
    time_base = Fraction(probe["streams"][0]["time_base"])
    clocks = [[int(packet[field]) for field in ("dts", "pts", "duration")] for packet in probe["packets"]]
    keys = [index for index, packet in enumerate(probe["packets"]) if "K" in packet["flags"]]
    expected_times = [Fraction(index, RATE) for index in range(PICTURES)]
    if ([pts * time_base for _, pts, _ in clocks] != expected_times
            or [dts * time_base for dts, _, _ in clocks] != expected_times
            or any(duration * time_base != Fraction(1, RATE) for _, _, duration in clocks)
            or keys != list(range(0, PICTURES, gop))):
        raise ValueError(f"Mux timestamps or GOP differs for {path}: {clocks} and {keys}")
    return clocks, keys


def scale(plane):
    words = plane.astype(np.uint16)
    return ((words[::2, ::2] + words[::2, 1::2] + words[1::2, ::2] + words[1::2, 1::2] + 2)
            >> 2).astype(np.uint8)


def normalize_and_scale(path, dest, codec):
    frames = []
    with path.open("rb") as raw, dest.open("wb") as scaled:
        for _ in range(PICTURES):
            hashes = []
            for index in range(3):
                width = UHD_WIDTH if index == 0 else UHD_WIDTH // 2
                height = UHD_HEIGHT if codec == "prores" or index == 0 else UHD_HEIGHT // 2
                size = width * height
                if codec == "prores":
                    wide = np.frombuffer(raw.read(size * 2), dtype="<u2").reshape(height, width)
                    converted = np.clip((wide + 2) >> 2, 16, 235) if index == 0 else np.clip(
                        (wide[::2] + wide[1::2] + 4) >> 3, 16, 240)
                else:
                    converted = np.frombuffer(raw.read(size), dtype=np.uint8).reshape(height, width)
                plane = scale(converted).tobytes()
                scaled.write(plane)
                hashes.append(sha256(plane).hexdigest())
            frames.append(dict(zip(PLANES, hashes, strict=True)))
        if raw.read(1):
            raise ValueError("Unconsumed decoded frame bytes")
    return frames


def verify_donor(codec, source, raw, planes, reference):
    if digest(source) != reference["sha256"][source.name]:
        raise ValueError(f"{source} differs from the archived compressed fixture")
    if codec == "prores":
        if digest(raw) != reference["decoded_yuv422p10le_sha256"]:
            raise ValueError(f"{source} differs from the archived decoded ProRes")
        expected = [dict(zip(PLANES, (frame["scaled_yuv420p"][plane] for plane in ("y", "cb", "cr"))))
                    for frame in reference["frames"]]
    else:
        expected = [{plane: frame["box"][plane.upper()] for plane in PLANES}
                    for frame in reference["frames_in_display_order"][:PICTURES]]
    if planes != expected:
        raise ValueError(f"{codec} scaled planes differ from the archived fixture")


def check_secondary(tool, decoder, expected_hash, label, elementary, video):
    check = tool.output / f"{label}-{Path(decoder).name}.i420"
    if isinstance(decoder, Path):
        tool.execute(f"decode-{label}-dec265", [decoder, "-q", "-t", 0, "-o", check, elementary])
    else:
        tool.decode(f"decode-{label}-{decoder}", video, decoder, check)
    digest_found = digest(check)
    check.unlink()
    if expected_hash != digest_found:
        raise ValueError(f"Secondary decoder {decoder} disagreed for {label}")
    return digest_found


def avc_compatibility(tool, source):
    cases = {}
    for name, bframes in (("high-cabac-ip", 0), ("high-cabac-reordered", 2)):
        video = tool.output / f"avc-{name}.mp4"
        decoded = tool.output / f"avc-{name}.i420"
        tool.encode(f"generate-avc-{name}", source, UHD_WIDTH, UHD_HEIGHT, "avc", PICTURES, video,
                    avc_high=True, bframes=bframes)
        probe = tool.probe(video, "avc", UHD_WIDTH, UHD_HEIGHT, "yuv420p", profile="High")
        tool.check_headers("avc", video, stream_input=True, avc_cabac=True)
        frame_types = tool.decode(f"decode-avc-{name}", video, "h264", decoded)
        packets = probe["packets"]
        scale = Fraction(probe["streams"][0]["time_base"])
        pts = [int(packet["pts"]) for packet in packets]
        dts = [int(packet["dts"]) for packet in packets]
        if bframes:
            if ("B" not in frame_types or pts == sorted(pts)
                    or [stamp * scale for stamp in sorted(pts)] != [Fraction(i, RATE) for i in range(PICTURES)]
                    or any(later <= earlier for earlier, later in zip(dts, dts[1:]))):
                raise ValueError("Expected reordered AVC B pictures")
        else:
            check_timestamps(probe, PICTURES, video)
            if frame_types != ["I"] + ["P"] * (PICTURES - 1):
                raise ValueError("Expected AVC High CABAC IDR/P compatibility fixture")
        cases[name] = {"file_sha256": digest(video), "decoded_sha256": digest(decoded),
                       "stream": probe["streams"][0], "display_order_frame_types": frame_types,
                       "packet_pts": pts, "packet_dts": dts}
        decoded.unlink()
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--donor", type=Path, required=True)
    parser.add_argument("--ffmpeg", type=Path, required=True)
    parser.add_argument("--ffprobe", default=shutil.which("ffprobe"))
    parser.add_argument("--dec265", type=Path)
    parser.add_argument("--qp", type=int, default=24, choices=range(1, 52))
    args = parser.parse_args()
    donor, out = args.donor.resolve(), args.out.resolve()
    out.mkdir(parents=True)
    tool = MediaTools(args.ffmpeg.resolve(), out, args.qp, args.ffprobe)
    prores = donor / "work/prores/held-out-camera-15s/input.mov"
    fixture = donor / "work/3/heldout-preflight"
    hevc = fixture / "input.hevc"
    reference_paths = {"prores": prores.parent / "reference/manifest.json", "hevc": fixture / "manifest.json"}
    references = {codec: json.loads(path.read_text()) for codec, path in reference_paths.items()}
    avc = out / "avc-input.mp4"
    dec265 = args.dec265.resolve() if args.dec265 else donor / "work/1T/mc-camera-final/build/dec265/dec265"
    # Create a true progressive CAVLC/IDR/P input from six independently decoded native UHD frames.
    avc_source = fixture / "decoded.yuv"
    if digest(avc_source) != references["hevc"]["sha256"][avc_source.name]:
        raise ValueError(f"{avc_source} differs from the archived decoded fixture")
    tool.encode("generate-avc-input", avc_source, UHD_WIDTH, UHD_HEIGHT, "avc", 3, avc)
    versions = tool.run("tool-version", ["-version"]).decode().splitlines()
    result = {"scope": "software reference at all decode/scale/encode/host mux stages", "qp_or_av1_crf": args.qp,
              "ffmpeg_sha256": digest(tool.path), "ffmpeg_version": versions[0],
              "video_probe": {"path": str(tool.probe_path), "version": tool.probe_version},
              "inputs": {}, "routes": {}}
    if dec265.is_file():
        result["dec265"] = {"path": str(dec265), "sha256": digest(dec265)}

    for name, path, decoder in (("prores", prores, "prores"), ("avc", avc, "h264"), ("hevc", hevc, "hevc")):
        raw = out / f"{name}-decoded.yuv"
        hd = out / f"{name}-scaled.i420"
        pixel_format = "yuv422p10le" if name == "prores" else "yuv420p"
        metadata = tool.probe(path, name, UHD_WIDTH, UHD_HEIGHT, pixel_format)
        frame_types = tool.decode(f"decode-{name}-input", path, decoder, raw, pixel_format)
        scaled_planes = normalize_and_scale(raw, hd, name)
        if name in references:
            verify_donor(name, path, raw, scaled_planes, references[name])
        if name == "prores":
            check_timestamps(metadata, 1, path)
        elif name == "avc":
            check_timestamps(metadata, 3, path)
            tool.check_headers(name, path, stream_input=True)
        if name != "prores" and (frame_types[0] != "I" or not set(frame_types) <= {"I", "P"}):
            raise ValueError(f"Unexpected coded input picture types for {name}: {frame_types}")
        result["inputs"][name] = {"file_sha256": digest(path), "decoded_sha256": digest(raw),
                                  "stream": metadata["streams"][0], "frame_types": frame_types,
                                  "scaled_sha256": digest(hd), "scaled_plane_sha256": scaled_planes}
        if name == "avc":
            result["inputs"][name]["generation_source"] = {
                "path": str(avc_source), "sha256": references["hevc"]["sha256"][avc_source.name],
                "frames": PICTURES,
            }
        else:
            result["inputs"][name]["archived_manifest"] = str(reference_paths[name])
        if name == "hevc":
            result["inputs"][name]["picture_timestamps"] = "Raw Annex B at 30 fps from donor manifest"

        for codec, output_decoder in (("av1", "libdav1d"), ("avc", "h264"), ("hevc", "hevc")):
            modes = {"low-delay": 3} if codec == "av1" else {"all-intra": 1, "low-delay": 3}
            route = result["routes"][f"{name}-to-{codec}"] = {}
            for mode, gop in modes.items():
                label = f"{name}-to-{codec}-{mode}"
                video, pixels = out / f"{label}.mp4", out / f"{label}.i420"
                tool.encode(f"encode-{label}", hd, HD_WIDTH, HD_HEIGHT, codec, gop, video)
                elementary, route[mode] = tool.check_mux(codec, video, gop)
                frame_types = tool.decode(f"decode-{label}", video, output_decoder, pixels)
                if frame_types != ["I" if index % gop == 0 else "P" for index in range(PICTURES)]:
                    raise ValueError(f"Unexpected decoded output picture types for {label}: {frame_types}")
                output_hash = digest(pixels)
                decoders = {output_decoder: output_hash}
                secondary = {"av1": "libaom-av1", "avc": "libopenh264", "hevc": dec265}.get(codec)
                if secondary is not None and (not isinstance(secondary, Path) or secondary.is_file()):
                    decoders[Path(secondary).name] = check_secondary(
                        tool, secondary, output_hash, label, elementary, video)
                route[mode].update(score(hd, pixels), frame_types=frame_types, decoded_sha256=decoders)
                pixels.unlink()
        raw.unlink()
        save_json(out / "result.json", result)
        save_json(out / "commands.json", tool.commands)
    result["avc_compatibility"] = avc_compatibility(tool, avc_source)
    save_json(out / "result.json", result)
    save_json(out / "commands.json", tool.commands)


if __name__ == "__main__":
    main()
