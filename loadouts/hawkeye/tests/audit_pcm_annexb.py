#!/usr/bin/env python3
"""Bind archived PCM fixture bytes to SPS claims and separately paced bitrates."""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory


ANNEX_B = re.compile(rb"\x00\x00(?:\x00)?\x01")
TRACE_FIELD = re.compile(r"\]\s+\d+\s+(\w+)\s+[01]+\s+=\s+(\d+)\s*$", re.M)
AVC_FIELDS = (
    "profile_idc", "constraint_set0_flag", "constraint_set1_flag", "level_idc",
    "pic_width_in_mbs_minus1", "pic_height_in_map_units_minus1", "frame_mbs_only_flag",
    "frame_cropping_flag", "frame_crop_left_offset", "frame_crop_right_offset",
    "frame_crop_top_offset", "frame_crop_bottom_offset", "timing_info_present_flag",
    "num_units_in_tick", "time_scale", "fixed_frame_rate_flag",
    "nal_hrd_parameters_present_flag", "vcl_hrd_parameters_present_flag",
    "entropy_coding_mode_flag",
)
HEVC_FIELDS = (
    "general_profile_idc", "general_tier_flag", "general_level_idc",
    "pic_width_in_luma_samples", "pic_height_in_luma_samples", "conformance_window_flag",
    "conf_win_left_offset", "conf_win_right_offset", "conf_win_top_offset", "conf_win_bottom_offset",
    "chroma_format_idc", "bit_depth_luma_minus8", "bit_depth_chroma_minus8",
    "pcm_enabled_flag", "pcm_sample_bit_depth_luma_minus1",
    "pcm_sample_bit_depth_chroma_minus1", "log2_min_pcm_luma_coding_block_size_minus3",
    "log2_diff_max_min_pcm_luma_coding_block_size", "vui_timing_info_present_flag",
    "vui_num_units_in_tick", "vui_time_scale", "vui_poc_proportional_to_timing_flag",
    "vui_hrd_parameters_present_flag", "vps_timing_info_present_flag",
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def stock_trace(ffmpeg, sample, fields):
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-xerror", "-threads", "1",
           "-i", str(sample), "-map", "0:v:0", "-frames:v", "1", "-c", "copy",
           "-bsf:v", "trace_headers", "-f", "null", "-"]
    selected = defaultdict(set)
    proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
    for name, value in TRACE_FIELD.findall(proc.stderr):
        if name in fields:
            selected[name].add(int(value))
    require(all(len(values) == 1 for values in selected.values()), f"inconsistent SPS values in {sample.name}")
    return {key: selected[key].pop() for key in fields if key in selected}


def packet(kind, data, expected):
    require(sha256(data).hexdigest() == expected["output_sha256"] and len(data) == expected["output_bytes"],
            "elementary packet bytes differ from its oracle")
    nal_units = [unit for unit in ANNEX_B.split(data) if unit]
    nal_type = (lambda unit: unit[0] & 31) if kind == "avc" else (lambda unit: (unit[0] >> 1) & 63)
    types = [nal_type(unit) for unit in nal_units]
    allowed = {5, 7, 8, 9} if kind == "avc" else {19, 20, 32, 33, 34, 35}
    random_access = {5} if kind == "avc" else {19, 20}
    sps = 7 if kind == "avc" else 33
    require(set(types) <= allowed and types.count(sps) == 1 and sum(t in random_access for t in types) == 1,
            f"expected one all-IDR PCM VCL NAL per packet, got {types}")
    vcl = sum(len(unit) for unit, t in zip(nal_units, types, strict=True) if t in random_access)
    return {"sha256": expected["output_sha256"], "annex_b_bytes": len(data), "vcl_nal_bytes": vcl,
            "sps_nal_sha256": sha256(nal_units[types.index(sps)]).hexdigest(), "nal_types": types}


def stream_fields(kind, syntax):
    if kind == "avc":
        require([syntax[key] for key in ("profile_idc", "constraint_set0_flag", "constraint_set1_flag",
                                        "level_idc", "frame_mbs_only_flag")] == [66, 1, 1, 62, 1],
                "unexpected AVC profile or progressive signaling")
        size = [16 * (syntax["pic_width_in_mbs_minus1"] + 1), 16 * (syntax["pic_height_in_map_units_minus1"] + 1)]
        crop = [size[0] - 2 * sum(syntax.get(f"frame_crop_{edge}_offset", 0) for edge in ("left", "right")),
                size[1] - 2 * sum(syntax.get(f"frame_crop_{edge}_offset", 0) for edge in ("top", "bottom"))]
        require(syntax["fixed_frame_rate_flag"] == 1, "expected fixed AVC VUI timing")
        fixed = syntax["time_scale"] / (2 * syntax["num_units_in_tick"])
        return {"profile": "Constrained Baseline", "tier": None, "level": "6.2", "coded_size": size,
                "visible_size": crop, "vui_fixed_frame_rate_hz": fixed,
                "annex_a_max_vcl_bits_per_second": 800_000_000, "annex_a_max_nal_bits_per_second": 960_000_000}
    require([syntax[key] for key in ("general_profile_idc", "general_tier_flag", "general_level_idc",
                                    "chroma_format_idc", "bit_depth_luma_minus8", "bit_depth_chroma_minus8",
                                    "pcm_enabled_flag", "pcm_sample_bit_depth_luma_minus1",
                                    "pcm_sample_bit_depth_chroma_minus1")] == [1, 1, 186, 1, 0, 0, 1, 7, 7],
            "unexpected HEVC Main profile, tier, level or PCM signaling")
    size = [syntax["pic_width_in_luma_samples"], syntax["pic_height_in_luma_samples"]]
    crop = [size[0] - 2 * sum(syntax.get(f"conf_win_{edge}_offset", 0) for edge in ("left", "right")),
            size[1] - 2 * sum(syntax.get(f"conf_win_{edge}_offset", 0) for edge in ("top", "bottom"))]
    raw_clock = syntax["vui_time_scale"] / syntax["vui_num_units_in_tick"]
    require(syntax["vui_poc_proportional_to_timing_flag"] == 0, "expected no HEVC POC-to-timing proportionality")
    return {"profile": "Main", "tier": "High", "level": "6.2", "coded_size": size,
            "visible_size": crop, "vui_timing_basis_hz": raw_clock, "vui_fixed_frame_rate_hz": None,
            "annex_a_max_vcl_bits_per_second": 800_000_000, "annex_a_max_nal_bits_per_second": 880_000_000}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify_jm(ldecod, original, expected_bytes, checksum):
    with TemporaryDirectory(prefix="hawkeye-jm-decode-") as scratch:
        directory = Path(scratch)
        decoded = directory / "jm.i420"
        subprocess.run([str(ldecod), "-d", str(ldecod.with_name("decoder.cfg")),
                        "-p", f'InputFile="{original}"', "-p", f'OutputFile="{decoded}"', "-p", 'RefFile=""'],
                       cwd=directory, check=True, capture_output=True)
        require(decoded.stat().st_size == expected_bytes and digest(decoded) == checksum,
                "JM reconstruction differs from the FFmpeg visible samples")


def verify_avc_decoders(ffmpeg, ldecod, paths, manifest, visible_size):
    with TemporaryDirectory(prefix="hawkeye-avc-decode-") as scratch:
        directory = Path(scratch)
        original = directory / "capture.h264"
        with original.open("wb") as output:
            for path in paths:
                with path.open("rb") as encoded:
                    shutil.copyfileobj(encoded, output)
        require(digest(original) == manifest["capture_sha256"], "capture changed before decoder comparison")
        ffmpeg_hash = subprocess.check_output(
            [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-f", "h264", "-c:v", "h264",
             "-i", str(original), "-map", "0:v:0", "-fps_mode", "passthrough", "-pix_fmt", "yuv420p",
             "-c:v", "rawvideo", "-f", "hash", "-hash", "sha256", "-"], text=True).strip()
        checksum = manifest["i420_sha256"]["ffmpeg"]
        require(ffmpeg_hash == f"SHA256={checksum}", "FFmpeg reconstruction differs from the frozen hash")
        width, height = visible_size
        expected_bytes = len(paths) * width * height * 3 // 2
        verify_jm(ldecod, original, expected_bytes, checksum)
        return {"ffmpeg_sha256": checksum, "jm_sha256": checksum, "visible_i420_bytes": expected_bytes}


def fixture(ffmpeg, root, kind, cadence, visible_size, ldecod):
    manifest = json.loads((root / "manifest.json").read_bytes())
    extensions = {".h264"} if kind == "avc" else {".hevc", ".h265"}
    paths = sorted((path for path in root.iterdir()
                    if path.name.startswith(("expected-", "frame-")) and path.suffix in extensions),
                   key=lambda path: int(path.stem.split("-")[-1]))
    require(paths and len(paths) == len(manifest["frames"]), f"fixture packet count differs in {root.name}")
    encoded = sha256()
    frames = []
    for path, expected in zip(paths, manifest["frames"], strict=True):
        data = path.read_bytes()
        frames.append({"file": path.name, **packet(kind, data, expected)})
        encoded.update(data)
    require(encoded.hexdigest() == manifest["capture_sha256"], f"capture differs in {root.name}")
    require(len({frame["sps_nal_sha256"] for frame in frames}) == 1, f"SPS changed in {root.name}")
    syntax = stock_trace(ffmpeg, paths[0], AVC_FIELDS if kind == "avc" else HEVC_FIELDS)
    video = stream_fields(kind, syntax)
    require(video["visible_size"] == visible_size == manifest.get("output_size", visible_size),
            f"unexpected visible crop in {root.name}")
    rates = {}
    for rate in (cadence, 30):
        vcl = sum(frame["vcl_nal_bytes"] for frame in frames) * rate * 8 / len(frames)
        annex_b = sum(frame["annex_b_bytes"] for frame in frames) * rate * 8 / len(frames)
        rates[str(rate)] = {"vcl_nal_bits_per_second": vcl, "annex_b_bits_per_second": annex_b,
                            "vcl_exceeds_annex_a_max_br": vcl > video["annex_a_max_vcl_bits_per_second"]}
    result = {"fixture": root.name, "encoded_sha256": encoded.hexdigest(), "syntax": syntax,
              "video": video, "target_paced_hz": cadence, "rates_at_picture_cadence_hz": rates,
              "archived_stock_i420_sha256": manifest["i420_sha256"], "packets": frames}
    if kind == "avc" and ldecod is not None:
        result["independent_decode"] = verify_avc_decoders(ffmpeg, ldecod, paths, manifest, visible_size)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    fixtures = {
        f"{source}-{kind}-{mode}-v1": (kind, cadence, size)
        for source in ("prores", "avc", "hevc")
        for kind in ("avc", "hevc")
        for mode, cadence, size in (("physical", 32, [1920, 1080]), ("1440-physical", 24, [2560, 1440]))
    }
    parser.add_argument("fixture_root", type=Path, help="directory containing archived fixture bundles")
    parser.add_argument("--fixture", choices=fixtures, action="append", help="select a bundle to audit, repeat as needed")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ldecod", type=Path, help="JM AVC decoder with an adjacent decoder.cfg")
    args = parser.parse_args()
    ffmpeg = shutil.which(args.ffmpeg)
    if ffmpeg is None:
        parser.error("FFmpeg with trace_headers is required")
    selected = args.fixture or fixtures
    if args.ldecod and not any(fixtures[name][0] == "avc" for name in selected):
        parser.error("--ldecod requires at least one AVC output fixture")
    try:
        version = subprocess.check_output([ffmpeg, "-version"], text=True).splitlines()[0]
        ldecod = args.ldecod.resolve(strict=True) if args.ldecod else None
        tools = {"ffmpeg_version": version, "ffmpeg_sha256": digest(Path(ffmpeg))}
        if ldecod is not None:
            tools.update(jm_binary_sha256=digest(ldecod), jm_config_sha256=digest(ldecod.with_name("decoder.cfg")))
        tests = [fixture(ffmpeg, args.fixture_root / name, *fixtures[name], ldecod) for name in selected]
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"PCM audit failed: {error}\n")
    print(json.dumps({"scope": "Projected VCL and Annex B bitrate of archived diagnostic fixture packets",
                      **tools, "audit_script_sha256": digest(Path(__file__)), "fixtures": tests}, indent=2))


if __name__ == "__main__":
    main()
