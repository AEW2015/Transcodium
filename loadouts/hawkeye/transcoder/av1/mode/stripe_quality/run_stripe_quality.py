#!/usr/bin/env python3
"""Capture live AV1 stripe packets and score their independently decoded pixels."""

import argparse
from fractions import Fraction
from functools import partial
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
from statistics import mean
import subprocess


HERE = Path(__file__).resolve().parent
MODE = HERE.parent
AV1 = MODE.parent
HAWKEYE = AV1.parents[1]
STRIPE = MODE / "stripe_packet"
TOP = "av1_camera_bank_a_packet_tb"
SCALER = HAWKEYE / "quartus/hevc-av1-1080p-native-duplex/codec-rtl/planar_box2_packed.sv"
FRAME_BYTES = 1920 * 1080 * 3 // 2
PACKET_CAPACITY = 65536
LARGE_PACKET_CAPACITY = 131072
PACKET_PREFIX_BYTES = 15
TILE_CAPACITY = 32768
PROBE_TILE_CAPACITIES = (49152, 65534)
DEFAULT_QINDEX = 120
QUANTIZER_SITES = {
    "av1_camera_buffered_frame.sv": 1,
    "av1_camera_overlap_plane.sv": 2,
    "av1_camera_shared_chroma.sv": 2,
    "av1_dc_camera_tile_writer.sv": 1,
}
FAULT_NAMES = ("source", "source_response", "frame_prefix", "frame_assembler", "left_tile", "right_tile",
               "left_range_writer", "right_range_writer", "left_coefficients", "right_coefficients")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def checked_change(source, before, after):
    if source.count(before) != 1:
        raise ValueError("the sealed source changed at a quality capture anchor")
    return source.replace(before, after)


def quality_harness(work, verified, packet_capacity):
    ordered = work / "ordered.cpp"
    control = work / "reference.cpp"
    original = MODE / f"bank_a_packet/{TOP}.cpp"
    first = MODE / "bank_a_issue_packet/two-outstanding-bfm.patch"
    second = STRIPE / "stripe-bfm.patch"
    subprocess.run(["patch", "--batch", "--silent", "-o", ordered, original, first], check=True)
    subprocess.run(["patch", "--batch", "--silent", "-o", control, ordered, second], check=True)
    if digest(control) != verified["source_sha256"][f"{TOP}.cpp"]:
        raise ValueError("the reconstructed stripe harness differs from the verified source")
    text = control.read_text()
    text = checked_change(text, "const std::vector<uint8_t> &expected,", "std::ostream &capture,")
    text = checked_change(text, "size_t emitted = 0;", "std::vector<char> packet;\n        size_t emitted = 0;")
    text = checked_change(text, '        require(!dut.frame_error, "camera/Bank A RTL reported an error");',
                          '''        if (dut.frame_error) {
            std::cerr << "AV1_RTL_FAULT flags=" << dut.fault_flags
                      << " left_bytes=" << dut.left_tile_bytes << " right_bytes=" << dut.right_tile_bytes
                      << " frame_obu_bytes=" << dut.frame_obu_bytes << '\\n';
            require(false, "camera/Bank A RTL reported an error");
        }''')
    text = checked_change(text, '''                require(emitted < expected.size() && dut.out_byte == expected[emitted],
                        "Bank A packet differs at an accepted byte");
                ++emitted;
                require((emitted == expected.size()) == bool(dut.out_last), "packet ended at the wrong byte");''',
                          f'                require(emitted < {packet_capacity} && !packet_last_cycle, '
                          '"invalid packet boundary or size");\n'
                          '                packet.push_back(static_cast<char>(dut.out_byte));\n'
                          '                ++emitted;')
    text = checked_change(text, 'emitted == expected.size(), "surface fence preceded the final packet or native response"',
                           'emitted != 0, "surface fence preceded the final packet or native response"')
    text = checked_change(text, "                    std::cout << index",
                           "                    capture.write(packet.data(), packet.size());\n"
                           "                    capture.flush();\n"
                           '                    require(bool(capture), "cannot write the retired AV1 packet");\n'
                           "                    std::cout << index")
    text = checked_change(text, 'std::ifstream capture(argv[1], std::ios::binary), fixture(argv[2], std::ios::binary);\n'
                           '    require(capture && fixture, "missing camera or reference packet input");',
                           'std::ifstream input(argv[1], std::ios::binary);\n'
                           '    std::ofstream capture(argv[2], std::ios::binary);\n'
                           '    require(input && capture, "cannot open the camera pixels or packet capture");')
    begin = text.index("        std::array<uint8_t, 5> header;")
    end = text.index("\n    }\n    return 0;", begin)
    text = text[:begin] + '''        const std::array<uint8_t, 5> header{0, 0, 0, 0, 1};
        require(bool(input.read(reinterpret_cast<char *>(pixels.data()), frame_bytes)), "incomplete camera frame");
        bench.frame(pixels, capture, header, frame);''' + text[end:]
    harness = work / "quality.cpp"
    harness.write_text(text)
    return harness


def diagnostic_top(original, work):
    text = checked_change(original.read_text(), "    output logic stripe_activated, stripe_waiting\n",
                          "    output logic stripe_activated, stripe_waiting,\n"
                          "    output logic [9:0] fault_flags,\n"
                          "    output logic [15:0] left_tile_bytes, right_tile_bytes,\n"
                          "    output logic [17:0] frame_obu_bytes\n")
    text = checked_change(text, "    assign tile_request_fire",
                          """    assign fault_flags = {
        dut.packet.frame_encoder.tiles[1].engine.tile.writer.coeff_error,
        dut.packet.frame_encoder.tiles[0].engine.tile.writer.coeff_error,
        dut.packet.frame_encoder.tiles[1].engine.tile.writer.writer_error,
        dut.packet.frame_encoder.tiles[0].engine.tile.writer.writer_error,
        dut.packet.frame_encoder.tile_error,
        dut.packet.frame_encoder.assembler_error,
        dut.packet.frame_encoder.prefix_error,
        (|(dut.tile_rsp_valid & dut.tile_rsp_error)),
        dut.source_fault
    };
    assign left_tile_bytes = dut.packet.frame_encoder.tile_length[0];
    assign right_tile_bytes = dut.packet.frame_encoder.tile_length[1];
    assign frame_obu_bytes = dut.packet.frame_encoder.assemble.packet_bytes;
    assign tile_request_fire""")
    target = work / original.name
    target.write_text(text)
    return target


def compile_model(tool, work, top, sources, options):
    env = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    obj = work / f"{top}-obj"
    log = work / f"{top}-build.log"
    with log.open("w") as out:
        compiled = subprocess.run([tool, "--cc", "--exe", "--build", "-j", "1", "-Wall", "--top-module", top,
                                   "--Mdir", obj, *options, *sources], env=env, stdout=out, stderr=subprocess.STDOUT)
    if compiled.returncode:
        raise ValueError("\n".join(log.read_text().splitlines()[-35:]))
    return obj / f"V{top}"


def stage_packet_capacity(source, work, tile_capacity, packet_capacity):
    text = checked_change(source.read_text(), "    av1_two_tile_obu assemble (",
                          f"    av1_two_tile_obu #(.FRAME_CAPACITY({packet_capacity - PACKET_PREFIX_BYTES}), "
                          f".TILE_CAPACITY({tile_capacity})) assemble (")
    if tile_capacity > TILE_CAPACITY:
        # The range writer reserves an extra bit so it can represent a full RAM.
        # Scratch stays below 64 KiB so every valid length fits the original tile length field.
        text = checked_change(text, "        logic [31:0] samples[3];",
                              """        logic [31:0] samples[3];
        logic [16:0] scratch_tile_length;
        assign tile_length[t] = scratch_tile_length[15:0];
        always_ff @(posedge clk) begin
            if (!rst && scratch_tile_length[16]) $fatal(1, "tile scratch extent exceeded 16 bits");
        end""")
        text = checked_change(text, "        av1_camera_buffered_autoborders engine (",
                              f"        av1_camera_buffered_autoborders #(.CAPACITY({tile_capacity})) engine (")
        text = checked_change(text, ".tile_length(tile_length[t]), .tile_error(tile_error[t])",
                              ".tile_length(scratch_tile_length), .tile_error(tile_error[t])")
    target = work / source.name
    target.write_text(text)
    return target


def stage_quantizer(source, work, qindex):
    text = source.read_text()
    default = f"8'd{DEFAULT_QINDEX}"
    if text.count(default) != QUANTIZER_SITES[source.name]:
        raise ValueError(f"the sealed quantizer sites changed in {source.name}")
    target = work / source.name
    target.write_text(text.replace(default, f"8'd{qindex}"))
    return target


def stage_luma_windows(sources, work, tile_capacity, left, right):
    capacity = f" #(.CAPACITY({tile_capacity}))" if tile_capacity > TILE_CAPACITY else ""
    parameter = "    parameter logic [5:0] LUMA_FREQUENCIES = 6'd20,\n"
    edits = {
        "av1_camera_overlap_plane.sv": (
            ("    parameter int PLANE = 0,\n", "    parameter int PLANE = 0,\n" + parameter),
            ("CHROMA ? 6'd10 : 6'd20", "CHROMA ? 6'd10 : LUMA_FREQUENCIES"),
        ),
        "av1_camera_buffered_tile.sv": (
            ("    parameter int CAPACITY = 32768,\n", "    parameter int CAPACITY = 32768,\n" + parameter),
            ("#(.PLANE(0)) luma (", "#(.PLANE(0), .LUMA_FREQUENCIES(LUMA_FREQUENCIES)) luma ("),
        ),
        "av1_camera_buffered_autoborders.sv": (
            ("    parameter int CAPACITY = 32768,\n", "    parameter int CAPACITY = 32768,\n" + parameter),
            ("#(.CAPACITY(CAPACITY)) tile", "#(.CAPACITY(CAPACITY), .LUMA_FREQUENCIES(LUMA_FREQUENCIES)) tile"),
        ),
        "av1_camera_buffered_frame.sv": (
            (f"av1_camera_buffered_autoborders{capacity} engine (",
             f"av1_camera_buffered_autoborders #(.CAPACITY({tile_capacity}), "
             f".LUMA_FREQUENCIES(t == 0 ? 6'd{left} : 6'd{right})) engine ("),
        ),
    }
    staged = []
    for source in sources:
        if source.name not in edits:
            staged.append(source)
            continue
        text = source.read_text()
        for before, after in edits[source.name]:
            text = checked_change(text, before, after)
        target = work / source.name
        target.write_text(text)
        staged.append(target)
    return tuple(staged)


def build_packet_model(tool, work, tile_capacity, packet_capacity, qindex, *, testbench=diagnostic_top,
                       range_variant=None, luma_frequencies=20, left_luma_frequencies=None, source_overrides=None,
                       lint_rules=()):
    receipt = STRIPE / "camera-stripe-packet-result.json"
    verified = json.loads(receipt.read_text())
    tile = run_path(str(MODE / "buffered_borders/test_av1_camera_buffered_autoborders.py"))["codec_sources"]()
    sources = (*tile, AV1 / "prefix/av1_camera_frame_prefix.sv", AV1 / "entropy/av1_two_tile_obu.sv",
               MODE / "frame/av1_camera_nv12_source.sv", MODE / "frame/av1_camera_buffered_frame.sv",
               MODE / "packet/av1_camera_packet_prefix.sv", MODE / "camera_packet/av1_camera_buffered_packet.sv",
               MODE / "stripe_prefetch/av1_camera_stripe_reader.sv", MODE / "stripe_prefetch/av1_camera_stripe_buffer.sv",
               STRIPE / "av1_camera_stripe_packet.sv", STRIPE / f"{TOP}.sv")
    for source in sources:
        if digest(source) != verified["source_sha256"].get(source.name):
            raise ValueError(f"{source.name} differs from the verified stripe replay")
    sources = tuple(stage_packet_capacity(source, work, tile_capacity, packet_capacity) if source.name == "av1_camera_buffered_frame.sv"
                    else testbench(source, work) if source.name == f"{TOP}.sv"
                    else range_variant(source, work) if range_variant and source.name == "av1_tile_range_writer.sv"
                    else source for source in sources)
    if qindex != DEFAULT_QINDEX:
        sources = tuple(stage_quantizer(source, work, qindex) if source.name in QUANTIZER_SITES else source
                        for source in sources)
    if left_luma_frequencies is not None and left_luma_frequencies != luma_frequencies:
        sources = stage_luma_windows(sources, work, tile_capacity, left_luma_frequencies, luma_frequencies)
    elif luma_frequencies != 20:
        original, = [source for source in sources if source.name == "av1_camera_overlap_plane.sv"]
        target = work / original.name
        text = checked_change(original.read_text(), "CHROMA ? 6'd10 : 6'd20", f"CHROMA ? 6'd10 : 6'd{luma_frequencies}")
        target.write_text(text)
        sources = tuple(target if source == original else source for source in sources)
    if source_overrides:
        if source_overrides.keys() - {source.name for source in sources}:
            raise ValueError("an overridden source does not belong to the sealed stripe model")
        sources = tuple(source_overrides.get(source.name, source) for source in sources)
    harness = quality_harness(work, verified, packet_capacity)
    lint = work / "stripe.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/av1_tile_range_writer.sv"\n' +
                    ''.join(f'{rule}\n' for rule in lint_rules))
    executable = compile_model(tool, work, TOP, tuple(p for p in sources if p.suffix != ".svh") + (harness,),
                               ["--assert", "--output-split", "10000", "-Wno-PINCONNECTEMPTY",
                                f"-I{AV1 / 'quality'}", f"-I{AV1 / 'entropy'}", lint])
    return executable, receipt, harness


def scale_reference(args, tool, work):
    if args.source_is_nv12:
        if args.input.stat().st_size < FRAME_BYTES * args.frames:
            raise ValueError("the FPGA scaler source is too short")
        return args.input, None
    ffprobe = args.ffprobe or args.ffmpeg.with_name("ffprobe")
    probe = subprocess.check_output([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                     "stream=width,height,avg_frame_rate,pix_fmt", "-of", "json", args.input], text=True)
    stream, = json.loads(probe)["streams"]
    if (stream["width"], stream["height"], stream["pix_fmt"], Fraction(stream["avg_frame_rate"])) != (3840, 2160, "yuv420p", args.fps):
        raise ValueError("expected original 3840×2160 8-bit 4:2:0 input at the declared frame rate")
    lint = work / "box-rounding.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/planar_box2_packed.sv"\n')
    model = compile_model(tool, work, "planar_box2_packed", [SCALER, HERE / "planar_box2_camera_tb.cpp"],
                          ["-GINPUT_BYTES=16", lint])
    nv12 = work / "rtl-scaled.nv12"
    with (work / "decode-input.log").open("wb") as decode_log, (work / "scale.log").open("wb") as scale_log:
        with subprocess.Popen([args.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-threads", "2",
                               "-i", args.input, "-map", "0:v:0", "-frames:v", str(args.frames), "-f", "rawvideo",
                               "-pix_fmt", "yuv420p", "-threads", "2", "pipe:1"], stdout=subprocess.PIPE, stderr=decode_log) as decoder:
            scaled = subprocess.run([model, nv12, str(args.frames)], stdin=decoder.stdout, stdout=scale_log, stderr=subprocess.STDOUT)
            decoder.stdout.close()
            if scaled.returncode or decoder.wait():
                raise ValueError("the independent software input decode or FPGA scaler did not complete")
    if nv12.stat().st_size != FRAME_BYTES * args.frames:
        raise ValueError("FPGA scaler geometry or frame count differs")
    return nv12, digest(SCALER)


def file_prefix_digest(path, size):
    result = sha256()
    with path.open("rb") as stream:
        while size:
            data = stream.read(min(size, 1024 * 1024))
            if not data:
                raise ValueError("input surface ended prematurely")
            result.update(data)
            size -= len(data)
    return result.hexdigest()


def fault_evidence(trace, scaled, packet_bytes, tile_capacity, qindex, packet_capacity=PACKET_CAPACITY):
    lines = trace.read_text().splitlines()
    match, = [re.fullmatch(r"AV1_RTL_FAULT flags=(\d+) left_bytes=(\d+) right_bytes=(\d+) frame_obu_bytes=(\d+)", line)
              for line in lines if line.startswith("AV1_RTL_FAULT ")]
    flags, left, right, frame_obu_bytes = map(int, match.groups())
    frame = sum(bool(re.fullmatch(r"\d+(?: \d+)*", line)) for line in lines)
    with scaled.open("rb") as stream:
        stream.seek(frame * FRAME_BYTES)
        pixels = stream.read(FRAME_BYTES)
    if len(pixels) != FRAME_BYTES or not flags or flags >= 1 << len(FAULT_NAMES):
        raise ValueError("the RTL fault did not identify a valid frame and failing stage")
    return {"scope": "Held-out 1080p AV1 stripe RTL fault before packet retirement", "physical_hardware": False,
            "qindex": qindex, "tile_scratch_capacity_bytes": tile_capacity, "packet_capacity_bytes": packet_capacity,
            "frame_obu_capacity_bytes": packet_capacity - PACKET_PREFIX_BYTES, "failed_frame_index": frame,
            "failed_frame_nv12_sha256": sha256(pixels).hexdigest(), "total_retired_packet_bytes": packet_bytes,
            "fault_flags": flags, "active_faults": [name for i, name in enumerate(FAULT_NAMES) if flags & (1 << i)],
            "left_tile_bytes_at_fault": left, "right_tile_bytes_at_fault": right,
            "minimum_tile_payload_bytes_at_fault": left + right,
            "complete_packet_bytes_at_fault": frame_obu_bytes + PACKET_PREFIX_BYTES if flags == 8 else None}


def decode_exact(args, encoded, work):
    pixels = work / "decoded.i420"
    outputs = {}
    for codec, path in (("libdav1d", pixels), ("libaom-av1", work / "independent.i420")):
        subprocess.run([args.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-threads", "2",
                        "-f", "obu", "-c:v", codec, "-i", encoded, "-f", "rawvideo", "-pix_fmt", "yuv420p",
                        "-threads", "2", path], check=True)
        if path.stat().st_size != FRAME_BYTES * args.frames:
            raise ValueError(f"{codec} did not decode every output picture")
        outputs[codec] = digest(path)
    if len(set(outputs.values())) != 1:
        raise ValueError("dav1d and libaom decoded different pixels")
    (work / "independent.i420").unlink()
    return pixels, outputs


def score(args, scaled, pixels, work):
    report_path = work / "vmaf.json"
    raw = ["-f", "rawvideo", "-video_size", "1920x1080", "-framerate", str(args.fps)]
    subprocess.run([args.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror",
                    *raw, "-pixel_format", "yuv420p", "-i", pixels, *raw, "-pixel_format", "nv12", "-i", scaled,
                    "-filter_complex", "[1:v]format=yuv420p[ref];[0:v][ref]libvmaf=log_fmt=json:log_path=vmaf.json:"
                    "model=version=vmaf_v0.6.1:n_threads=2:shortest=1:repeatlast=0",
                    "-frames:v", str(args.frames), "-f", "null", "-"], cwd=work, check=True)
    scores = [frame["metrics"]["vmaf"] for frame in json.loads(report_path.read_text())["frames"]]
    if len(scores) != args.frames:
        raise ValueError("VMAF frame count differs from the capture")
    index = 0.05 * (len(scores) - 1)
    lower = int(index)
    ranking = sorted(scores)
    p05 = ranking[lower] + (ranking[min(lower + 1, len(scores) - 1)] - ranking[lower]) * (index - lower)
    return {"mean": mean(scores), "p05": p05, "minimum": min(scores), "per_frame_scores": scores}


def software_comparison_capture(args, scaled, target_bitrate, work, *, threads=4):
    work.mkdir(mode=0o700)
    duration = Fraction(args.frames, 1) / args.fps
    requested = round(target_bitrate)
    options = ["-c:v", "libaom-av1", "-usage", "realtime", "-cpu-used", "8", "-tiles", "2x1", "-g", "1",
               "-lag-in-frames", "0", "-threads", str(threads), "-row-mt", "1", "-pix_fmt", "yuv420p"]
    candidates = []
    for attempt in range(3):
        capture = work / f"libaom-{attempt}.obu"
        subprocess.run([args.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-f", "rawvideo",
                        "-video_size", "1920x1080", "-pixel_format", "nv12", "-framerate", str(args.fps), "-i", scaled,
                        "-frames:v", str(args.frames), *options, "-b:v", str(requested), "-f", "obu", capture], check=True)
        observed = float(capture.stat().st_size * 8 / duration)
        if observed <= 0:
            raise ValueError("the libaom baseline emitted no packet bytes")
        error = (observed - target_bitrate) / target_bitrate
        candidates.append((abs(error), error, requested, observed, capture))
        if abs(error) <= 0.03:
            break
        requested = max(1000, round(requested * target_bitrate / observed))
    _, error, requested, observed, capture = min(candidates)
    return capture, {"encoder_options": options, "requested_bits_per_second": requested,
                     "delivered_bits_per_second": observed, "relative_bitrate_error": error,
                     "within_three_percent": abs(error) <= 0.03, "encoded_sha256": digest(capture)}


def compare_software(args, scaled, target_bitrate, work):
    capture, result = software_comparison_capture(args, scaled, target_bitrate, work)
    pixels = work / "libaom-decoded.i420"
    subprocess.run([args.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-f", "obu",
                    "-c:v", "libdav1d", "-i", capture, "-f", "rawvideo", "-pix_fmt", "yuv420p", "-threads", "2", pixels], check=True)
    if pixels.stat().st_size != FRAME_BYTES * args.frames:
        raise ValueError("the matched-gop software baseline has the wrong picture count")
    return {**result, "decoded_i420_sha256": digest(pixels), "vmaf": score(args, scaled, pixels, work)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--source-is-nv12", action="store_true", help="use an independently checked FPGA scaler output")
    parser.add_argument("--frames", type=int, default=300)
    parser.add_argument("--fps", type=Fraction, default=Fraction(30000, 1001))
    parser.add_argument("--ffmpeg", type=lambda value: Path(value).absolute(), required=True)
    parser.add_argument("--ffprobe", type=lambda value: Path(value).absolute(), help="defaults to ffprobe beside FFmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--compare-software", action="store_true", help="measure a matched-gop libaom baseline")
    parser.add_argument("--probe-tile-capacity", type=int, choices=PROBE_TILE_CAPACITIES, default=TILE_CAPACITY,
                        help="try larger tile scratch RAM")
    parser.add_argument("--probe-packet-capacity", type=int, choices=(LARGE_PACKET_CAPACITY,), default=PACKET_CAPACITY,
                        help="test a larger assembler and capture limit in the standalone model")
    parser.add_argument("--probe-qindex", type=int, default=DEFAULT_QINDEX,
                        help="test a fixed qindex in the staged encoder model (1–255)")
    parser.add_argument("--luma-frequencies", type=int, default=20,
                        help="retain a square of this width in each luma transform")
    parser.add_argument("--merge-regular-normalize", action="store_true",
                        help="use the checked fast regular interval writer")
    args = parser.parse_args()
    if args.frames < 1 or args.fps <= 0:
        parser.error("the frame count and frame rate must be positive")
    if not 1 <= args.probe_qindex <= 255:
        parser.error("the diagnostic qindex must be between 1 and 255")
    if not 1 <= args.luma_frequencies <= 32:
        parser.error("the luma frequency window must be between 1 and 32")
    work = args.output
    work.mkdir(mode=0o700)
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    scaled, scaler_hash = scale_reference(args, tool, work)
    tile_capacity = args.probe_tile_capacity
    packet_capacity = args.probe_packet_capacity
    qindex = args.probe_qindex
    interval = None
    if args.merge_regular_normalize:
        from profile_stripe_tiles import fast_binary_range_writer

        interval = partial(fast_binary_range_writer, skip_zero_shift=True, merge_regular_normalize=True)
    model, receipt, harness = build_packet_model(tool, work, tile_capacity, packet_capacity, qindex,
                                                  range_variant=interval, luma_frequencies=args.luma_frequencies)
    stage_hashes = {name: digest(work / name) for name in (*QUANTIZER_SITES, f"{TOP}.sv", "av1_tile_range_writer.sv")
                    if (work / name).is_file()}
    encoded = work / "camera.av1.obu"
    trace = work / "packets.log"
    with trace.open("wb") as log:
        capture = subprocess.run([model, scaled, encoded, str(args.frames), "38", "4"], stdout=log, stderr=subprocess.STDOUT)
    if capture.returncode:
        fault = work / "fault.json"
        if "AV1_RTL_FAULT " in trace.read_text():
            evidence = fault_evidence(trace, scaled, encoded.stat().st_size, tile_capacity, qindex, packet_capacity)
            evidence.update(stripe_receipt_sha256=digest(receipt), capture_driver_sha256=digest(harness),
                            staged_source_sha256=stage_hashes)
            fault.write_text(json.dumps(evidence, indent=2) + "\n")
            raise SystemExit(f"AV1 RTL frame {evidence['failed_frame_index']} fault: {fault}")
        capture.check_returncode()
    frames = [tuple(map(int, line.split())) for line in trace.read_text().splitlines()]
    if [row[0] for row in frames] != list(range(args.frames)) or sum(row[1] for row in frames) != encoded.stat().st_size:
        raise ValueError("encoded frame count or byte total differs from the fenced capture")
    decoded, stock = decode_exact(args, encoded, work)
    metrics = score(args, scaled, decoded, work)
    duration = Fraction(args.frames, 1) / args.fps
    bitrate = float(Fraction(encoded.stat().st_size * 8) / duration)
    worst = max(row[3] for row in frames)
    result = {"scope": "Live stripe RTL standalone AV1 encoder quality at 1080p", "physical_hardware": False,
              "source_sha256": digest(args.input), "frames": args.frames, "duration_seconds": float(duration),
              "fps": str(args.fps), "software_decoded_input_reference": not args.source_is_nv12,
              "scaler_rtl_sha256": scaler_hash, "rtl_scaled_nv12_sha256": file_prefix_digest(scaled, FRAME_BYTES * args.frames),
              "stripe_receipt_sha256": digest(receipt), "capture_driver_sha256": digest(harness),
              "tile_scratch_capacity_bytes": tile_capacity, "packet_capacity_bytes": packet_capacity,
              "staged_source_sha256": stage_hashes, "vmaf_model": "vmaf_v0.6.1",
              "ffmpeg_sha256": digest(args.ffmpeg), "qindex": qindex, "gop": 1,
              "luma_frequency_window": args.luma_frequencies, "merge_regular_normalize": args.merge_regular_normalize,
              "encoded_sha256": digest(encoded), "bits_per_second": bitrate,
              "maximum_packet_bytes": max(row[1] for row in frames), "worst_model_cycles": worst,
              "projected_worst_fps_at_125_mhz": 125e6 / worst, "stock_decoded_i420_sha256": stock, "vmaf": metrics}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    if args.compare_software:
        baseline = compare_software(args, scaled, bitrate, work / "software-baseline")
        (work / "software-baseline.json").write_text(json.dumps(baseline, indent=2) + "\n")
    print({"frames": args.frames, "vmaf_mean": metrics["mean"], "vmaf_p05": metrics["p05"], "maximum_packet_bytes": result["maximum_packet_bytes"]})


if __name__ == "__main__":
    main()
