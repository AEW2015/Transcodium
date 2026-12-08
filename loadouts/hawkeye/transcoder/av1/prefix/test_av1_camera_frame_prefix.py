#!/usr/bin/env python3
"""Check camera frame-prefix bytes with FFmpeg and directed bitstream cases."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re
from runpy import run_path
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
TOP = "av1_camera_frame_prefix"
TRACE = re.compile(r"\[trace_headers @ [^\]]+\]\s+(.*)")
FIELD = re.compile(r"(\d+)\s+(\S+)\s+([01]+)\s+=\s+(-?\d+)")
SEQUENCE_PROFILE = {
    "seq_profile": 0, "still_picture": 0, "reduced_still_picture_header": 0,
    "timing_info_present_flag": 0, "initial_display_delay_present_flag": 0,
    "operating_points_cnt_minus_1": 0, "operating_point_idc[0]": 0,
    "max_frame_width_minus_1": 1919, "max_frame_height_minus_1": 1079,
    "frame_id_numbers_present_flag": 0, "use_128x128_superblock": 0,
    "enable_order_hint": 1, "seq_choose_screen_content_tools": 1,
    "order_hint_bits_minus_1": 6, "enable_superres": 0, "enable_cdef": 0,
    "enable_restoration": 0, "high_bitdepth": 0, "mono_chrome": 0,
    "separate_uv_delta_q": 0, "film_grain_params_present": 0,
}
FRAME_PROFILE = {
    "show_existing_frame": 0, "frame_type": 0, "show_frame": 1,
    "allow_screen_content_tools": 0, "frame_size_override_flag": 0,
    "render_and_frame_size_different": 0, "uniform_tile_spacing_flag": 1,
    "tile_cols_log2": 1, "tile_rows_log2": 0, "tile_size_bytes_minus1": 1,
    "delta_q_y_dc.delta_coded": 0, "delta_q_u_dc.delta_coded": 0,
    "delta_q_u_ac.delta_coded": 0, "using_qmatrix": 0, "segmentation_enabled": 0,
    "delta_q_present": 0, "tx_mode": 1, "tile_start_and_end_present_flag": 0,
}
CONFIGURATION = (
    "base_q_idx", "order_hint", "disable_cdf_update", "disable_frame_end_update_cdf", "context_update_tile_id",
    "loop_filter_level[0]", "loop_filter_level[1]", "loop_filter_level[2]", "loop_filter_level[3]",
    "loop_filter_sharpness", "loop_filter_delta_enabled", "reduced_tx_set",
)


def directed_prefix(fields):
    qindex, order, no_update, no_end_update, tile, y0, y1, u, v, sharpness, filter_delta, reduced = fields
    if qindex == 0 or not (y0 or y1) and (u or v):
        return None
    bits = ["0001", str(no_update), "00", f"{order:07b}", "0"]
    if not no_update:
        bits.append(str(no_end_update))
    bits += ["1100", str(tile), "01", f"{qindex:08b}", "000000", f"{y0:06b}{y1:06b}"]
    if y0 or y1:
        bits.append(f"{u:06b}{v:06b}")
    bits.append(f"{sharpness:03b}{filter_delta}")
    if filter_delta:
        bits.append("0")
    bits += ["0", str(reduced)]
    header = "".join(bits)
    return int(header.ljust((len(header) + 7) // 8 * 8, "0"), 2).to_bytes((len(header) + 7) // 8, "big") + b"\0"


def directed():
    rng = Random(19402)
    for qindex in (1, 20, 21, 60, 61, 112, 120, 124, 255):
        for adaptive in (0, 1):
            for chroma_filter in (0, 1):
                for deltas in (0, 1):
                    levels = (rng.randrange(1, 64), rng.randrange(64), rng.randrange(64), rng.randrange(64))
                    if not chroma_filter:
                        levels = (0, 0, 0, 0)
                    fields = (qindex, rng.randrange(128), adaptive, rng.randrange(2), rng.randrange(2),
                              *levels, rng.randrange(8), deltas, rng.randrange(2))
                    yield fields, directed_prefix(fields)
    for fields in ((0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0), (120, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0)):
        yield fields, None


def trace_sections(ffmpeg, source):
    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info", "-f", "obu", "-i", source,
               "-map", "0:v:0", "-c:v", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"]
    result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True, text=True)
    section, fields = None, {}
    for line in result.stderr.splitlines():
        match = TRACE.search(line)
        if not match:
            continue
        content = match[1]
        if content in ("Sequence Header", "Frame Header", "Tile Group", "OBU header"):
            if section:
                yield section, fields
            section, fields = content, {}
        elif (field := FIELD.fullmatch(content)) and section:
            fields[field[2]] = (int(field[1]), int(field[4]))
    if section:
        yield section, fields


def require_profile(fields, profile, label):
    for name, value in profile.items():
        if fields.get(name, (None, None))[1] != value:
            raise ValueError(f"{label} uses an unsupported {name}")


def camera_frames(ffmpeg, source, obus):
    prefixes = list(payload for kind, _, payload in obus(source.read_bytes()) if kind == 6)
    pending = None
    frame_count = 0
    checked_sequences = 0
    for section, fields in trace_sections(ffmpeg, source):
        if section == "Sequence Header":
            require_profile(fields, SEQUENCE_PROFILE, source.name)
            checked_sequences += 1
        if section == "Frame Header":
            if pending is not None:
                raise ValueError("missing parsed tile group for the preceding AV1 frame")
            pending = fields
        elif section == "Tile Group" and pending is not None:
            require_profile(pending | fields, FRAME_PROFILE, source.name)
            if pending.get("loop_filter_delta_update", (None, 0))[1] != 0:
                raise ValueError("reference uses custom loop-filter deltas")
            start = pending["show_existing_frame"][0]
            tile_group = fields["tile_start_and_end_present_flag"][0]
            if (tile_group - start) % 8 or frame_count >= len(prefixes):
                raise ValueError("frame OBU and FFmpeg tile-group boundaries differ")
            count = (tile_group - start) // 8 + 1
            prefix = prefixes[frame_count][:count]
            configuration = tuple(pending.get(name, (None, 0))[1] for name in CONFIGURATION)
            frame_count += 1
            pending = None
            yield configuration, prefix
    if not checked_sequences or frame_count != len(prefixes) or not frame_count or pending is not None:
        raise ValueError(f"incomplete parsed camera frame prefixes in {source.name}")


def encode_q120_reference(aomenc, scaler_i420, work, camera_profile):
    output = work / "camera-q120.obu"
    profile = [argument if argument != "--cq-level=28" else "--cq-level=30" for argument in camera_profile]
    with (work / "encoder.log").open("w") as log:
        subprocess.run([aomenc.resolve(), *profile, "--loopfilter-control=0", "--reduced-tx-type-set=1",
                        "--limit=6", "-o", output, scaler_i420.resolve()], check=True, stdout=log,
                       stderr=subprocess.STDOUT)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera-obu", type=Path, action="append", default=[], help="two-tile Blackmagic camera reference OBU capture")
    parser.add_argument("--scaler-i420", type=Path, help="original-camera P1 scaler surface for a new libaom q120 reference")
    parser.add_argument("--aomenc", type=Path, help="libaom 3.8.2 aomenc for the q120 camera reference")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    if bool(args.scaler_i420) != bool(args.aomenc):
        parser.error("generating the q120 reference requires both the scaler surface and aomenc")

    camera = run_path(str(HERE.parent / "scan/replay_lossy_range.py"))
    vectors = list(directed())
    samples = []
    with TemporaryDirectory(prefix="hawkeye-camera-frame-prefix-") as workspace:
        work = Path(workspace)
        sources = list(args.camera_obu)
        if args.scaler_i420:
            q120 = encode_q120_reference(args.aomenc, args.scaler_i420, work, camera["PROFILE"])
            sources.append(q120)
        for source in sources:
            frames = list(camera_frames(args.ffmpeg, source, camera["obus"]))
            if args.scaler_i420 and source == q120 and len(frames) != 6:
                raise ValueError("expected all six q120 camera frames")
            vectors.extend(frames)
            samples.append({"capture_sha256": sha256(source.read_bytes()).hexdigest(), "pictures": len(frames),
                            "base_qindices": sorted({fields[0] for fields, _ in frames}),
                            "bytes_per_prefix": sorted({len(prefix) for _, prefix in frames}),
                            "prefixes_sha256": sha256(b"".join(prefix for _, prefix in frames)).hexdigest()})
        fixture = work / "prefixes.txt"
        with fixture.open("w") as output:
            for fields, prefix in vectors:
                print(*fields, "E" if prefix is None else prefix.hex(), file=output)
        log = work / "compile.log"
        with log.open("w") as output:
            compilation = subprocess.run([args.verilator, "--cc", "--exe", "--build", "-Wall", "-j", "2",
                                          "--top-module", TOP, "--Mdir", work / "obj", HERE / f"{TOP}.sv",
                                          HERE / f"{TOP}_tb.cpp"], stdout=output, stderr=subprocess.STDOUT)
        if compilation.returncode:
            raise SystemExit(log.read_text())
        cases = int(subprocess.check_output([work / "obj" / f"V{TOP}", fixture], text=True))
        if cases != len(vectors):
            raise ValueError("incomplete frame-prefix replay")
    report = {"scope": "Fixed-profile AV1 uncompressed keyframe and two-tile group prefix",
              "physical_hardware": False, "full_encoded_stream": False, "rtl_sha256": sha256((HERE / f"{TOP}.sv").read_bytes()).hexdigest(),
              "directed_cases": cases - sum(source["pictures"] for source in samples),
              "invalid_configuration_cases": 2, "reset_with_pending_output": True,
              "ffmpeg_trace_validated_sources": samples}
    serialized = json.dumps(report, indent=2) + "\n"
    if args.receipt:
        args.receipt.write_text(serialized)
    print(serialized, end="")


if __name__ == "__main__":
    main()
