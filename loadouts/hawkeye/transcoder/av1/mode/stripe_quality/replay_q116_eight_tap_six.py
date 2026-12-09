#!/usr/bin/env python3
"""Replay six original camera packets on the opt-in Q8 and compare the verified box output."""

from argparse import ArgumentParser
from fractions import Fraction
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess
import sys
from tempfile import TemporaryDirectory

from capture_p1_q118_oracle import camera_packets, decoded_digest
from capture_q116_eight_tap_first_frame import ENCODER_PROOF_SHA, ENCODER_SHA, Y_1080, Y_UHD
from compare_camera_end_to_end import SCORER, SCALE, compare
from replay_p1_wide_av1 import fixture_timestamps, paced_bench
from replay_q116_eight_tap_first_frame import DECK_RESULT, FRAME_BYTES, FRAME_LINES
from replay_q116_shards import checked_rows
from replay_wide_av1_transport import HAWKEYE
from stage_p1_wide_av1 import HERE, P1, canonical, paired_sources, replace, sha
from stage_q116_eight_tap import PARENT
from test_prores_luma_column_raster import CLIP_SHA, digest


COUNT, PERIOD_NS, DEADLINE_NS = 6, 31_250_000, 50_000_000
STOCK_BYTES = Y_UHD * 4
BOX_ORACLE = HERE / "p1-q116-camera-oracle.json"
Q8_FIRST = HERE / "p1-q116-eight-tap-first-frame-oracle.json"


def ffmpeg_source(args):
    return [args.ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-cpuflags", "0", "-threads", "1",
            "-i", args.clip, "-map", "0:v:0", "-frames:v", str(COUNT)]


def controls(args):
    base, _, _ = paired_sources(args.deck)
    profile = json.loads((args.deck / "profile.json").read_text())
    identity = profile["source_identity"]
    cancel = json.loads(DECK_RESULT.read_text())
    box_oracle = json.loads(BOX_ORACLE.read_text())
    box_board = json.loads((args.box_run / "result.json").read_text())
    first = json.loads(Q8_FIRST.read_text())
    if (base != cancel["candidate_base_id"] or digest(args.deck / "profile.json") != cancel["candidate_profile_sha256"] or
            sha(canonical(identity)) != base or identity["parent"] != PARENT or first["eight_tap_deck_id"] != base):
        raise ValueError("exact verified opt-in eight-tap deck required")
    if digest(args.encoder) != ENCODER_SHA or digest(args.encoder_proof) != ENCODER_PROOF_SHA:
        raise ValueError("expected the verified da58770 packet model")
    if (digest(args.clip) != CLIP_SHA or box_board["frames"] != COUNT or box_board["base_id"] != PARENT or
            box_board["submitted_packet_sha256"] != box_oracle["submitted_prores_packet_sha256"] or
            box_board["capture_sha256"] != box_oracle["camera_obu_sha256"] or
            digest(args.box_run / "capture.obu") != box_oracle["camera_obu_sha256"]):
        raise ValueError("expected the original clip and the exact six-picture box board result")
    return profile, box_oracle, box_board, first


def prepare(args, box, first):
    packet_stream = args.output / "private-original-six.prores"
    subprocess.run([*ffmpeg_source(args), "-c:v", "copy", "-f", "data", packet_stream], check=True, timeout=60)
    fixture = args.output / "fixture"
    fixture.mkdir()
    packets = []
    with packet_stream.open("rb") as stream:
        for index, expected in enumerate(box["submitted_prores_packet_sha256"]):
            size = int.from_bytes(stream.read(4), "big")
            if not 28 < size <= 4_194_304:
                raise ValueError(f"invalid original ProRes packet size at picture {index}")
            data = size.to_bytes(4, "big") + stream.read(size - 4)
            if len(data) != size or data[4:8] != b"icpf" or sha(data) != expected:
                raise ValueError(f"native ProRes packet {index} differs")
            (fixture / f"frame-{index}.prores").write_bytes(data)
            packets.append({"bytes": size, "sha256": expected})
        if stream.read(1):
            raise ValueError("original six-picture packet stream has trailing bytes")
    with TemporaryDirectory(prefix="q8-six-stock-", dir=args.output) as scratch:
        work = Path(scratch)
        executable, stock, one_stock, reference = [work / name for name in ("filter", "stock.yuv", "one.yuv", "ref.yuv")]
        subprocess.run([args.cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", HERE / "prores_q8_luma_oracle.c", "-o", executable], check=True)
        subprocess.run([*ffmpeg_source(args), "-pix_fmt", "yuv422p10le", "-threads:v", "1", "-f", "rawvideo", stock],
                       check=True, timeout=60)
        box_raw = args.output / "private-box.nv12"
        q8_raw = args.output / "private-q8.nv12"
        hashes = []
        with stock.open("rb") as stream, box_raw.open("xb") as box_output, q8_raw.open("xb") as q8_output:
            for index in range(COUNT):
                picture = stream.read(STOCK_BYTES)
                if len(picture) != STOCK_BYTES:
                    raise ValueError("short stock ProRes picture")
                one_stock.write_bytes(picture)
                subprocess.run([executable, one_stock, reference], check=True, timeout=60)
                planes = reference.read_bytes()
                box_frame = planes[Y_UHD:Y_UHD + FRAME_BYTES]
                q8_frame = planes[Y_UHD + FRAME_BYTES:] + box_frame[Y_1080:]
                if len(q8_frame) != FRAME_BYTES or (index == 0 and sha(q8_frame) != first["filtered_nv12_sha256"]):
                    raise ValueError("fixed-point luma surface differs from the verified first picture")
                box_output.write(box_frame)
                q8_output.write(q8_frame)
                hashes.append({"box_sha256": sha(box_frame), "q8_sha256": sha(q8_frame)})
            if stream.read(1):
                raise ValueError("more than six stock pictures")
    if digest(box_raw) != box["scaler_nv12_sha256"]:
        raise ValueError("independent box surfaces differ from the six-picture control")
    return packets, fixture, box_raw, q8_raw, hashes


def q8_oracle(args, raw, first, identity, fixture):
    obu = args.output / "camera.av1.obu"
    with (args.output / "packets.log").open("xb") as trace:
        subprocess.run([args.encoder, raw, obu, str(COUNT), "38", "4"], cwd=args.deck / "model-project", stdout=trace,
                       stderr=subprocess.STDOUT, check=True, timeout=420)
    rows, _ = checked_rows(args.output, COUNT, {"packet_capacity_bytes": identity["packet_capacity_bytes"],
                                                 "tile_scratch_capacity_bytes": identity["tile_capacity_bytes"]})
    lengths = [row[1] for row in rows]
    oracle = camera_packets(obu.read_bytes(), lengths, count=COUNT)
    if oracle[:1] != first["encoded_frames"]:
        raise ValueError("first Q8 access unit differs from the verified one-picture replay")
    with obu.open("rb") as stream:
        for index, length in enumerate(lengths):
            (fixture / f"frame-{index}.obu").write_bytes(stream.read(length))
    decoders = {name: decoded_digest(args.ffmpeg, name, obu, COUNT * FRAME_BYTES) for name in ("libdav1d", "libaom-av1")}
    if len(set(decoders.values())) != 1:
        raise ValueError("stock decoders disagree on the six-filtered-picture oracle")
    return obu, oracle, decoders


def six_surface_probe(output):
    source = (HERE / "p1_eight_tap_surface_probe.sv").read_text()
    source = replace(source, "    int checked_lines;", "    int checked_lines, fd, sequence_id;")
    source = replace(source, "        int fd, loaded;\n", "")
    source = replace(source, "        loaded = $fread(expected, fd);\n"
                     "        if (loaded != FRAME_BYTES || $fgetc(fd) != -1) $fatal(1, \"independent Q8 NV12 size differs\");\n"
                     "        $fclose(fd);\n", "")
    source = replace(source, "        int first_byte;", "        int first_byte, loaded;")
    source = replace(source, "            checked_lines = 0;\n        end else begin",
                     "            checked_lines = 0;\n            sequence_id = -1;\n        end else begin")
    source = replace(source, "                active = 1;\n", """                sequence_id++;
                if (sequence_id >= 6) $fatal(1, "too many Q8 pictures");
                loaded = $fread(expected, fd);
                if (loaded != FRAME_BYTES) $fatal(1, "short Q8 reference frame");
                active = 1;
""")
    source = replace(source, '                $display("PRORES_EIGHT_TAP_SURFACE_EXACT bytes=%0d lines=%0d ns=%0t", FRAME_BYTES, checked_lines, $time);',
                     '                $display("PRORES_EIGHT_TAP_SURFACE_EXACT sequence=%0d bytes=%0d lines=%0d ns=%0t",\n'
                     '                         sequence_id, FRAME_BYTES, checked_lines, $time);\n'
                     '                if (sequence_id == 5 && $fgetc(fd) != -1) $fatal(1, "trailing Q8 reference bytes");')
    target = output / "six-surface-probe.sv"
    target.write_text(source)
    return target


def board_model(args, profile, q8_raw, fixture, packets, oracle):
    sys.path.insert(0, str(P1))
    try:
        native = run_path(str(P1 / "replay_p1_stripe.py"))
        upload = run_path(str(HAWKEYE / "tests/prores-lt-functional/compare_p1_upload_width.py"))
    finally:
        sys.path.pop(0)
    project = args.deck / "model-project"
    identity = profile["source_identity"]
    control = json.loads((HERE / "p1-q116-sixty-oracle.json").read_text())
    timestamps = control["source_timestamps"][:COUNT]
    if [frame["sha256"] for frame in packets] != control["submitted_prores_packet_sha256"][:COUNT]:
        raise ValueError("six immutable original timestamp/packet pairs differ")
    _, testbench = native["native_proof"](project)
    testbench = paced_bench(upload["wide_bench"](testbench), packets)
    capacity, caps = identity["packet_capacity_bytes"], identity["c2h_caps"]
    testbench = replace(testbench, "OUTPUT_STRIDE = 65536;", f"OUTPUT_STRIDE = {capacity};")
    testbench = replace(testbench, "row.output_capacity = 65536;", f"row.output_capacity = {capacity};")
    signature = "        if (value != 32'h48444332) $fatal(1, \"C2H signature missing\");"
    testbench = replace(testbench, signature, signature + f"\n        bar_read(32'h488, value);\n"
                        f"        if (value != 32'h{caps:08x}) $fatal(1, \"wide C2H capability missing\");")
    bench = args.output / "board_tb.sv"
    bench.write_text(testbench)
    header = args.output / "fixed_hevc_fixture.svh"
    arrays = []
    for kind, entries in (("input", packets), ("output", oracle)):
        lengths = ", ".join(str(frame["bytes"]) for frame in entries)
        arrays.append(f"localparam int {kind}_bytes [{COUNT}] = '{{{lengths}}};\n")
    header.write_text("".join(arrays) + fixture_timestamps(timestamps))
    board = native["BOARD"]
    helper, common = board["HELPER"], board["COMMON"] / "rtl"
    obj, tool = args.output / "obj", helper["resolve_tool"](args.verilator)
    env = helper["verilator_environment"](tool)
    memory = args.output / "memory.sv"
    memory.write_text(replace((common / "memory.sv").read_text(), "sequence_id < 24", f"sequence_id < {COUNT}"))
    probe = six_surface_probe(args.output)
    command = [tool, "--binary", "-j", "1", "--Mdir", obj, "--output-split", "10000", "-CFLAGS", "-O2",
               "--timing", "--assert", "-Wno-fatal", "--top-module", "hawkeye_pio_replay_tb", f"-I{args.output}",
               *native["model_sources"](project), common / "ip_model.sv", memory, common / "arria10_pr_avmm_bfm.sv", bench,
               HAWKEYE / "tests/prores-lt-functional/p1_surface_fence_probe.sv", probe]
    helper["run_logged"](command, project, args.output / "build.log", env)
    log, capture = args.output / "replay.log", args.output / "capture.obu"
    helper["run_logged"]([obj / "Vhawkeye_pio_replay_tb", f"+fixture={fixture}", f"+capture={capture}",
                          f"+scaler-nv12={q8_raw}", f"+pace-ns={PERIOD_NS}", "+timeout-ns=300000000"], project, log, env)
    return log, capture, timestamps, {name.name: digest(name) for name in (bench, header, memory, probe)}


def measured_board(log, capture, obu, oracle):
    if digest(capture) != digest(obu):
        raise ValueError("captured AV1 differs from the exact Q8 oracle")
    trace = log.read_text()
    origin, = map(int, re.findall(r"^PRORES_DUPLEX_RELEASE_START ns=(\d+)$", trace, re.M))
    completions = [tuple(map(int, row)) for row in re.findall(r"^PRORES_DUPLEX_NATIVE_EXACT sequence=(\d+) bytes=(\d+) ns=(\d+)$", trace, re.M)]
    if [row[:2] for row in completions] != [(index, packet["bytes"]) for index, packet in enumerate(oracle)] or f"HAWKEYE_PRORES_NATIVE_DUPLEX_EXACT frames={COUNT} " not in trace:
        raise ValueError("native capture did not retire the six original pictures in order")
    observed = [tuple(map(int, row)) for row in re.findall(r"^PRORES_EIGHT_TAP_SURFACE_EXACT sequence=(\d+) bytes=(\d+) lines=(\d+) ns=(\d+)$",
                                                          trace, re.M)]
    surface_times = [tuple(map(int, row)) for row in re.findall(r"^PRORES_STRIPE_SURFACE sequence=(\d+) ns=(\d+)$", trace, re.M)]
    if [row[:3] for row in observed] != [(index, FRAME_BYTES, FRAME_LINES) for index in range(COUNT)] or [(seq, stamp) for seq, _, _, stamp in observed] != surface_times:
        raise ValueError("missing exact acknowledgment of every independent NV12 surface")
    fences = [tuple(map(int, row)) for row in re.findall(r"^PRORES_STRIPE_FENCED sequence=(\d+) stripe=(\d+) lines=(\d+) ns=(\d+)$",
                                                        trace, re.M)]
    if len(fences) != COUNT * 17:
        raise ValueError("wrong stripe-fence count")
    details = []
    for index, size, end in completions:
        release = origin + index * PERIOD_NS
        own = [row[1:] for row in fences if row[0] == index]
        offsets = [stamp - release for _, _, stamp in own]
        if [stripe for stripe, _, _ in own] != list(range(17)) or [lines for _, lines, _ in own] != [5760] * 16 + [5040] or sorted(offsets) != offsets or not (0 < offsets[0] < offsets[-1] < surface_times[index][1] - release < end - release):
            raise ValueError(f"picture {index} fence order, geometry, or latency differs")
        details.append({"frame": index, "bytes": size, "release_ns": release, "host_received_ns": end,
                        "release_to_host_ns": end - release, "stripe_fences_ns_from_release": offsets})
    intervals = [b[2] - a[2] for a, b in zip(completions, completions[1:])]
    return {"frames": details, "fence_count": len(fences), "independent_scaler_bytes_checked": COUNT * FRAME_BYTES,
            "modeled_delivered_fps": (COUNT - 1) * 1e9 / sum(intervals), "max_completion_interval_ns": max(intervals),
            "worst_release_to_host_ns": max(frame["release_to_host_ns"] for frame in details),
            "deadline_misses": sum(frame["release_to_host_ns"] > DEADLINE_NS for frame in details)}


def matched_quality(args, capture, q8_decoders, box_oracle):
    reference = args.output / "private-lanczos.i420"
    subprocess.run([*ffmpeg_source(args), "-filter_threads", "1", "-vf", SCALE, "-threads:v", "1", "-pix_fmt", "yuv420p",
                    "-f", "rawvideo", reference], check=True, timeout=60)
    if reference.stat().st_size != COUNT * FRAME_BYTES:
        raise ValueError("matched Lanczos reference extent differs")
    canonical_measure = run_path(str(SCORER))["measure"]
    captures = {"box": args.box_run / "capture.obu", "q8": capture}
    scoring = {name: compare(args.ffmpeg, stream, reference, args.output / f"private-decoded-{name}.i420", COUNT,
                             Fraction(30_000, 1001), canonical_measure) for name, stream in captures.items()}
    if scoring["box"]["decoded_i420_sha256"] != box_oracle["stock_decoded_i420_sha256"] or scoring["q8"]["decoded_i420_sha256"] != q8_decoders:
        raise ValueError("matched quality decoding differs from the corresponding sealed oracle")
    return {"reference_sha256": digest(reference), "reference_filter": SCALE, **scoring,
            "q8_minus_box_vmaf": {key: scoring["q8"]["vmaf"][key] - scoring["box"]["vmaf"][key] for key in ("mean", "p05")}}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("deck", "clip", "encoder", "encoder_proof", "box_run", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    profile, box_oracle, box_board, first = controls(args)
    args.output.mkdir(mode=0o700)
    packets, fixture, box_raw, q8_raw, hashes = prepare(args, box_oracle, first)
    obu, q8_packets, q8_decoders = q8_oracle(args, q8_raw, first, profile["source_identity"], fixture)
    log, capture, timestamps, harness = board_model(args, profile, q8_raw, fixture, packets, q8_packets)
    controls_coverage = measured_board(log, capture, obu, q8_packets)
    quality = matched_quality(args, capture, q8_decoders, box_oracle)
    result = {"scope": "Six original Blackmagic packets, opt-in Q8 q116 board model and matched box comparison", "physical": False,
              "campaign_duration_seconds": COUNT * 1001 / 30_000, "candidate_base_id": profile["base_id"], "control_base_id": PARENT,
              "candidate_profile_sha256": digest(args.deck / "profile.json"), "control_board_sha256": digest(args.box_run / "result.json"),
              "original_source_sha256": CLIP_SHA, "original_packets": packets, "original_timestamps": timestamps,
              "source_time_base": "1/30000", "box_nv12_sha256": digest(box_raw), "q8_nv12_sha256": digest(q8_raw),
              "independent_surface_frames": hashes, "board_harness_sha256": harness, "board_replay_log_sha256": digest(log),
              "capture_sha256": digest(capture), "q8_av1_packets": q8_packets, "q8_board": controls_coverage,
              "box_board_fps": box_board["fps_first_to_last"], "matched_end_to_end_quality": quality}
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(args.output / "result.json", flush=True)
    if controls_coverage["deadline_misses"] or controls_coverage["modeled_delivered_fps"] <= 30:
        raise ValueError("six-picture Q8 replay did not meet cadence and latency")


if __name__ == "__main__":
    main()
