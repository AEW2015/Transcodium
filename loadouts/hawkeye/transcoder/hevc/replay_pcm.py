#!/usr/bin/env python3
"""Verify the HEVC I_PCM encoder and its independent decodes."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import subprocess


HERE = Path(__file__).resolve().parent
DEMO = HERE.parents[2]
DONOR = DEMO / "agilex5-hevc-av1"
FFMPEG = DEMO / "pcie_dp_ddr_overlay_a5_es/capture/tools/ffmpeg"
DEC265 = DONOR / "work/1T/mc-camera-final/build/dec265/dec265"
WIDTH, HEIGHT = 1920, 1080
CODED_HEIGHT = 1088
PICTURES = 6
RATE = 30
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2
CTU_BYTES = 16 * 16 + 2 * 8 * 8
START_CODE = b"\x00\x00\x00\x01"
END = b"\xfe\x40"
X265 = ("log-level=error:ctu=16:min-cu-size=16:pools=none:frame-threads=1:wpp=0:"
        "aud=0:repeat-headers=1:info=0:sao=0:no-deblock=1:bframes=0:ipratio=1:qp=24")


def digest(data):
    return sha256(data).hexdigest()


def from_bits(bits):
    padded = bits + "0" * (-len(bits) % 8)
    return int(padded, 2).to_bytes(len(padded) // 8, "big")


def escape(data):
    out = bytearray()
    zeros = 0
    for byte in data:
        if zeros == 2 and byte <= 3:
            out.append(3)
            zeros = 0
        out.append(byte)
        zeros = zeros + 1 if byte == 0 else 0
    return out


def locate(trace, name):
    return [(int(offset), int(value)) for offset, value in
            re.findall(rf"\]\s+(\d+)\s+{name}\s+[01]+\s+=\s+(-?\d+)", trace)]


def make_header(source, trace, *, width=WIDTH, height=HEIGHT):
    pcm_position, pcm = locate(trace, "pcm_enabled_flag")[0]
    slice_end, _ = locate(trace, "alignment_bit_equal_to_one")[-1]
    qp = 26 + locate(trace, "init_qp_minus26")[0][1] + locate(trace, "slice_qp_delta")[-1][1]
    dimensions = [locate(trace, key)[0][1] for key in (
        "pic_width_in_luma_samples", "pic_height_in_luma_samples",
        "log2_min_luma_coding_block_size_minus3", "log2_diff_max_min_luma_coding_block_size")]
    bottom_crop = locate(trace, "conf_win_bottom_offset")
    recorded_crop = bottom_crop[0][1] if bottom_crop else 0
    coded_height = (height + 15) // 16 * 16
    profiles = locate(trace, "general_profile_idc")[:2]
    template_profiles = {value for _, value in profiles}
    diagnostic_geometry = (width, height) != (WIDTH, HEIGHT)
    if (dimensions != [width, coded_height, 1, 0] or recorded_crop != (coded_height - height) // 2 or
            qp != 24 or pcm or (template_profiles != {1} and not (diagnostic_geometry and template_profiles == {0}))):
        raise ValueError("The reference parameter sets differ from the fixed encoder contract")

    header = bytearray()
    seen = []
    tier_positions = dict(zip((32, 33), (pos for pos, _ in locate(trace, "general_tier_flag")[:2]), strict=True))
    level_positions = dict(zip((32, 33), (pos for pos, _ in locate(trace, "general_level_idc")[:2]), strict=True))
    profile_positions = dict(zip((32, 33), (pos for pos, _ in profiles), strict=True))
    compatibility = locate(trace, r"general_profile_compatibility_flag\[1\]")[:2]
    compatibility_positions = dict(zip((32, 33), (pos for pos, _ in compatibility), strict=True))
    for nal in re.split(rb"\x00\x00(?:\x00)?\x01", source):
        if not nal:
            continue
        kind = (nal[0] >> 1) & 63
        if kind not in (32, 33, 34, 19, 20):
            continue
        raw = re.sub(rb"\x00\x00\x03", b"\x00\x00", nal)
        bits = "".join(f"{byte:08b}" for byte in raw)
        if kind in tier_positions:
            tier = tier_positions[kind]
            level = level_positions[kind]
            bits = bits[:tier] + "1" + bits[tier + 1:level] + f"{186:08b}" + bits[level + 8:]
            if template_profiles == {0}:
                profile = profile_positions[kind]
                main_compatibility = compatibility_positions[kind]
                bits = (bits[:profile] + "00001" + bits[profile + 5:main_compatibility] + "1" +
                        bits[main_compatibility + 1:])
        if kind == 33:
            # Enable I_PCM, 8-bit samples in all planes, min/max PCM CU 16,
            # and disable loop filtering on PCM blocks.
            pcm_fields = "1" + "01110111" + "010" + "1" + "1"
            bits = bits[:pcm_position] + pcm_fields + bits[pcm_position + 1:bits.rindex("1") + 1]
        if kind in (19, 20):
            bits = bits[:(slice_end + 8) // 8 * 8]
        header += START_CODE + escape(from_bits(bits))
        seen.append(kind)
    if seen[:3] != [32, 33, 34] or len(seen) != 4 or seen[3] not in (19, 20) or header[-1] == 0:
        raise ValueError("Expected one VPS, SPS, PPS and byte-aligned IDR header")
    return bytes(header)


def make_prefixes():
    # The part-mode CABAC context starts at pState=0, MPS=0 for I and QP 24.
    # Encode its only requested value (2Nx2N), then the PCM termination bin.
    # Between coding units the restarted arithmetic engine first sees the
    # zero end-of-slice bin. The context carries across the PCM samples.
    table = (DONOR / "rtl/hevc/hevc_cabac_tables.svh").read_text()
    lps_range = [int(word, 16) & 255 for word in re.findall(r"32'h([0-9a-fA-F]+)", table)]
    if len(lps_range) != 64:
        raise ValueError("Unexpected HEVC range table")
    result = []
    for unit in range(64):
        total = 510 if unit == 0 else 508
        least_probable = lps_range[max(0, unit - 1)]
        selected_range = least_probable if unit == 0 else total - least_probable
        offset = total - 1 if unit == 0 else selected_range - 1
        bits = f"{offset:09b}"
        while selected_range < 256:
            selected_range *= 2
            bits += "1"
        result.append(from_bits(bits.ljust(16, "0")))
    return result


def to_ctus(frame, *, width=WIDTH, height=HEIGHT):
    planes = ((0, width, height, 16), (width * height, width // 2, height // 2, 8),
              (width * height * 5 // 4, width // 2, height // 2, 8))
    body = bytearray()
    for y in range((height + 15) // 16):
        for x in range(width // 16):
            for base, pitch, rows, block in planes:
                for dy in range(block):
                    offset = base + min(y * block + dy, rows - 1) * pitch + x * block
                    body += frame[offset:offset + block]
    return body


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="six packed 8-bit I420 pictures at 30 fps")
    parser.add_argument("output", type=Path, help="fresh replay directory")
    parser.add_argument("--build", type=Path, required=True, help="existing donor replay to locate Verilator")
    parser.add_argument("--width", type=int, default=WIDTH)
    parser.add_argument("--height", type=int, default=HEIGHT)
    parser.add_argument("--rtl-reader", action="store_true", help="stage coding-unit samples through the NV12 DDR reader")
    args = parser.parse_args()
    width, height = args.width, args.height
    if width < 16 or width % 16 or height < 16 or height % 2:
        parser.error("PCM geometry requires a width multiple of 16 and an even height")
    if args.rtl_reader and (width, height) != (WIDTH, HEIGHT):
        parser.error("the existing DDR reader test fixture uses 1920x1080")
    frame_bytes = width * height * 3 // 2
    ctus_per_frame = width // 16 * ((height + 15) // 16)
    source, out, build = (path.resolve() for path in (args.input, args.output, args.build))
    pixels = source.read_bytes()
    if len(pixels) != PICTURES * frame_bytes:
        parser.error("input must contain exactly six I420 frames")
    out.mkdir(parents=True)

    commands = {}

    def run(name, argv, env=None):
        argv = list(map(str, argv))
        commands[name] = argv
        with (out / (name + ".log")).open("w") as log:
            subprocess.run(argv, cwd=out, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)

    ff = [FFMPEG, "-nostdin", "-v", "error"]
    input_options = ["-f", "rawvideo", "-framerate", RATE, "-video_size", f"{width}x{height}",
                     "-pixel_format", "yuv420p", "-i", source]
    color = ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
             "-chroma_sample_location", "left"]
    template_params = X265 + ":keyint=3:min-keyint=3"
    if (width, height) != (WIDTH, HEIGHT):
        # The template must retain 16x16 CTUs for the existing diagnostic
        # syntax. At larger levels x265 requires an explicit opt-in for it.
        template_params += ":allow-non-conformance=1"
    template = out / "template.hevc"
    run("template", ff + input_options + ["-frames:v", 1, "-c:v", "libx265", "-profile:v", "main", *color,
        "-x265-params", template_params, "-f", "hevc", template])
    run("template-headers", [FFMPEG, "-nostdin", "-v", "info", "-i", template, "-c", "copy", "-bsf:v", "trace_headers",
                             "-f", "null", "-"])
    header = make_header(template.read_bytes(), (out / "template-headers.log").read_text(), width=width, height=height)
    prefixes = make_prefixes()
    (out / "header.hex").write_text("".join(f"{byte:02x}\n" for byte in header))
    (out / "prefixes.hex").write_text("".join(prefix.hex() + "\n" for prefix in prefixes))

    expected = bytearray()
    samples = out / "ctu-samples.raw"
    with samples.open("wb") as sample_file:
        for index in range(PICTURES):
            frame = pixels[index * frame_bytes:(index + 1) * frame_bytes]
            cells = to_ctus(frame, width=width, height=height)
            sample_file.write(cells)
            coded = bytearray()
            for unit, offset in enumerate(range(0, len(cells), CTU_BYTES)):
                coded += prefixes[min(63, unit)] + cells[offset:offset + CTU_BYTES]
            expected += header + escape(coded + END)

    tool = Path(json.loads((build / "build-inputs.json").read_text())["command"][0])
    env = dict(os.environ)
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    rtl, harness = (HERE / name for name in ("hevc_pcm_encoder.sv", "hevc_pcm_tb.cpp"))
    source_files = [rtl, harness]
    if args.rtl_reader:
        reader = HERE.parent / "nv12_coding_unit_reader.sv"
        bench = HERE / "nv12_reader_tb.cpp"
        reader_obj = out / "reader-obj"
        ordered = out / "ctu-samples-rtl.raw"
        run("build-reader", [tool, "--cc", "--exe", "--build", "-j", 2, "--top-module", "nv12_coding_unit_reader",
                             "-GLUMA_PITCH=1952", "-GCHROMA_PITCH=1984", "--Mdir", reader_obj, reader, bench], env)
        run("rtl-reader", [reader_obj / "Vnv12_coding_unit_reader", source, ordered])
        if ordered.read_bytes() != samples.read_bytes():
            raise ValueError("The NV12 RTL reader changed coding-unit sample order")
        source_files.extend((reader, bench))
        samples = ordered
    run("build", [tool, "--cc", "--exe", "--build", "-j", 2, "--top-module", "hevc_pcm_encoder",
                  f"-GHEADER_BYTES={len(header)}", f"-GFRAME_CTUS={ctus_per_frame}",
                  "-CFLAGS", f"-DHEVC_FRAME_CTUS={ctus_per_frame}", "--Mdir", out / "obj", rtl, harness], env)
    encoded = out / "capture.hevc"
    run("rtl", [out / "obj/Vhevc_pcm_encoder", samples, encoded])
    if encoded.read_bytes() != expected:
        raise ValueError("RTL HEVC bytes differ from the syntax model")

    muxed = out / "capture.mp4"
    run("mux", ff + ["-r", RATE, "-i", encoded, "-c", "copy", "-video_track_timescale", 30000, muxed])
    reference = runpy.run_path(str(HERE.parent / "reference/software_references.py"))
    probe, probe_version, probe_build = reference["build_probe"](out)
    commands["build-probe"] = probe_build
    meta = json.loads(subprocess.check_output([probe, muxed], text=True))
    stream, = meta["streams"]
    expected_pts = [1000 * frame for frame in range(PICTURES)]
    packets = meta["packets"]
    if ([stream[key] for key in ("profile", "level", "width", "height", "pix_fmt", "time_base")]
            != ["Main", 186, width, height, "yuv420p", "1/30000"] or
            [p["pts"] for p in packets] != expected_pts or [p["dts"] for p in packets] != expected_pts or
            any(p["duration"] != 1000 or p["flags"] != "K" for p in packets)):
        raise ValueError("Main profile, Level 6.2 signaling, display crop or IDR timestamps disagree")

    outputs = {"ffmpeg": out / "decoded-ffmpeg.i420", "libde265": out / "decoded-de265.i420"}
    run("decode-ffmpeg", ff + ["-xerror", "-i", muxed, "-pix_fmt", "yuv420p", "-f", "rawvideo", outputs["ffmpeg"]])
    run("decode-de265", [DEC265, "-q", "-t", 0, "-o", outputs["libde265"], encoded])
    hashes = {name: digest(path.read_bytes()) for name, path in outputs.items()}
    if any(path.read_bytes() != pixels for path in outputs.values()):
        raise ValueError("Independent decoder did not reconstruct the original visible PCM samples")

    receipt = {"scope": "HEVC all-IDR Main I_PCM with staged CTU samples and independent reconstruction",
               "header_qp": 24, "signaled_level_idc": 186, "signaled_high_tier": True,
               "level_conformance_tested": False, "sample_layout": "Y16x16/Cb8x8/Cr8x8 by raster CTU",
               "sample_reader": "NV12 DDR RTL" if args.rtl_reader else "software fixture packing",
               "encoded_sha256": digest(expected), "muxed_sha256": digest(muxed.read_bytes()),
               "input_sha256": digest(pixels), "reconstruction_sha256": hashes,
               "header_sha256": digest(header), "frames": PICTURES, "metadata": meta, "probe_version": probe_version,
               "pcm_mbps": encoded.stat().st_size * 8 * RATE / (PICTURES * 1e6),
               "rtl_log_sha256": digest((out / "rtl.log").read_bytes()),
               "source_sha256": {path.name: digest(path.read_bytes()) for path in source_files}, "commands": commands}
    if (width, height) == (WIDTH, HEIGHT):
        anchor = out / "x265-anchor.hevc"
        run("x265-anchor", ff + input_options + ["-frames:v", PICTURES, "-c:v", "libx265", *color,
                                                "-x265-params", X265 + ":keyint=1:min-keyint=1", "-f", "hevc", anchor])
        anchor_decoded = out / "decoded-anchor.i420"
        run("decode-anchor", ff + ["-xerror", "-i", anchor, "-pix_fmt", "yuv420p", "-f", "rawvideo", anchor_decoded])
        quality = reference["score"](source, anchor_decoded)
        receipt["x265_mbps"] = anchor.stat().st_size * 8 * RATE / (PICTURES * 1e6)
        receipt["x265_psnr_db_yuv"] = quality["psnr_yuv_db"]
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / "result.json")


if __name__ == "__main__":
    main()
