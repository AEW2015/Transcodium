#!/usr/bin/env python3
"""Replay the sealed 300-picture Q8 luma reference with the existing a43436 q116 encoder."""

from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from runpy import run_path
from shutil import disk_usage
import subprocess
from tempfile import TemporaryDirectory

from replay_q116_shards import checked_rows
from replay_wide_av1_transport import digest
from score_captured_stripe import FRAME_BYTES, HAWKEYE, decoded_digest, score
from stage_p1_wide_av1 import HERE, paired_sources
from stage_q116_level41_high import CANDIDATE_PREFIX, CONTROL_PREFIX, checked_sequence_header, replace_sequence_prefix


BASE = "a43436fe93f7a2495dd28f3c653ceb51fb749eb6b28c62fd24ec472b8e86da93"
MIXER_FOUR = "60e1a197ab625cf1cb8286a4d6d2b1f65eb169f15ba5665bfc38cdd5829c8c3a"
EXECUTABLE = "29a150cfb47846054cc43d6f7f8ca3d28399e8c5655e45feebfbae06cec6fae9"
COUNT = 300
LUMA_BYTES = 1920 * 1080
SCALE = HERE / "mixer-luma-q8-result.json"
BOX_SCORE = HERE / "p1-q116-mixer-end-to-end-quality.json"
BOX_PROFILE = HERE / "held-out-q116-luma23-300-result.json"


def read(path):
    return json.loads(path.read_bytes())


def require(ok, error):
    if not ok:
        raise ValueError(error)


def verify_filtered(box, candidate, scaling):
    require(box.stat().st_size == candidate.stat().st_size == COUNT * FRAME_BYTES,
            "filter and box captures must contain exactly 300 complete NV12 surfaces")
    digests = {name: sha256() for name in ("box", "nv12", "luma", "chroma", "first_four")}
    with box.open("rb") as baseline, candidate.open("rb") as filtered:
        for frame in range(COUNT):
            old = memoryview(baseline.read(FRAME_BYTES))
            new = memoryview(filtered.read(FRAME_BYTES))
            require(len(old) == len(new) == FRAME_BYTES and old[LUMA_BYTES:] == new[LUMA_BYTES:],
                    f"Q8 frame {frame} differs from the original box chroma")
            for name, data in (("box", old), ("nv12", new), ("luma", new[:LUMA_BYTES]), ("chroma", new[LUMA_BYTES:])):
                digests[name].update(data)
            if frame < 4:
                digests["first_four"].update(new)
    observed = {name: value.hexdigest() for name, value in digests.items()}
    require(observed.pop("box") == scaling["box_nv12_sha256"] and
            observed.pop("first_four") == scaling["q116_four_picture_rtl"]["luma_q8_input_nv12_sha256"] and
            observed == scaling["filtered_sha256"], "Q8 stream and plane hashes differ from the sealed reference")
    return observed


def model_binary(campaign):
    paired = campaign / "paired"
    base, preps, _ = paired_sources(paired)
    identity = read(paired / "profile.json")["source_identity"]
    four = campaign / "mixer-four"
    result_file = four / "result.json"
    model = read(result_file)
    binary = four / "av1_camera_bank_a_packet_tb-obj/Vav1_camera_bank_a_packet_tb"
    pins = preps["model-project"]["direct_files"]
    require(base == model["candidate_base_id"] == BASE and checked_sequence_header(identity) and
            identity["codec_profile"]["qindex"] == 116 and digest(result_file) == MIXER_FOUR and digest(binary) == EXECUTABLE and
            digest(four / "quality.cpp") == model["harness_sha256"] and
            all(pins.get(name) == value == identity["rtl_changes_sha256"].get(name)
                for name, value in model["source_overrides_sha256"].items()),
            "the existing compiled q116 model or its four-picture provenance differs")
    return binary


def render_reference(ffmpeg, source, graph, count, output):
    return [ffmpeg, "-y", "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-threads", "1",
            "-i", source, "-map", "0:v:0", "-filter_threads", "1", "-vf", graph,
            "-frames:v", str(count), "-fps_mode", "passthrough", "-threads", "1", "-f", "rawvideo", output]


def checked_color_scoring(ffmpeg, source, output, fps, scale_graph, clips):
    """Check that the rating graph preserves the reference and decoded sample values."""
    measure = run_path(str(HAWKEYE / "tests/score_output_quality.py"))["measure"]
    count = 4
    result = {"frames_per_capture": count, "results": {}}
    with TemporaryDirectory(prefix="mixer-color-check-", dir=output) as temporary:
        work = Path(temporary)
        reference = work / "reference.i420"
        nv12 = work / "reference.nv12"
        prefix = work / "test.obu"
        decoded = work / "decoded.i420"
        for path, graph in ((reference, scale_graph), (nv12, scale_graph.replace("format=yuv420p", "format=nv12"))):
            subprocess.run(render_reference(ffmpeg, source, graph, count, path), check=True)
        result["lanczos_reference_i420_sha256"] = digest(reference)
        for label, (capture, packet_sizes) in clips.items():
            extent = sum(packet_sizes[:count])
            with capture.open("rb") as file:
                prefix.write_bytes(file.read(extent))
            require(prefix.stat().st_size == extent, f"{label} is missing the first four packets")
            decoding = subprocess.run([ffmpeg, "-y", "-nostdin", "-hide_banner", "-v", "info", "-xerror", "-threads", "1",
                                       "-f", "obu", "-c:v", "libdav1d", "-i", prefix, "-map", "0:v:0", "-vf", "showinfo",
                                       "-c:v", "rawvideo", "-pix_fmt", "yuv420p", "-threads", "1", "-f", "rawvideo", decoded],
                                      check=True, capture_output=True, text=True)
            color = re.findall(r"color_range:(\S+) color_space:(\S+) color_primaries:(\S+) color_trc:(\S+)", decoding.stderr)
            require(color == [("tv", "unknown", "unknown", "unknown")] * count,
                    f"{label} does not decode in the sealed limited-range AV1 color configuration")
            canonical = measure(ffmpeg, "1080p", fps, decoded, reference, extent)
            streamed = score(ffmpeg, prefix, nv12, work, count, fps)
            require(canonical["frame_metrics"] == streamed["frame_quality"] and
                    canonical["libvmaf_version"] == streamed["libvmaf_version"],
                    f"{label} streaming color conversion differs from the canonical I420 scoring pair")
            result["results"][label] = {"decoded_i420_sha256": canonical["decoded_sha256"],
                                        "decoded_color": dict(zip(("range", "matrix", "primaries", "transfer"), color[0])),
                                        "vmaf_mean": canonical["vmaf"]["mean"],
                                        "identical_per_frame_vmaf_psnr_ssim": True}
    return result


def streamed_score(ffmpeg, source, capture, output, fps, scale_graph):
    with TemporaryDirectory(prefix="mixer-lanczos-", dir=output) as temporary:
        fifo = Path(temporary) / "reference.nv12"
        os.mkfifo(fifo)
        render = render_reference(ffmpeg, source, scale_graph.replace("format=yuv420p", "format=nv12"), COUNT, fifo)
        with (output / "lanczos-render.log").open("xb") as log, subprocess.Popen(render, stderr=log) as producer:
            try:
                measured = score(ffmpeg, capture, fifo, output, COUNT, fps)
            finally:
                try:
                    producer.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    producer.terminate()
            require(producer.wait(timeout=4) == 0, "the streamed independent Lanczos reference failed")
    return measured


def finish(campaign, source, box, box_obu, filtered, output, ffmpeg):
    model_binary(campaign)
    scaling, baseline, profile = read(SCALE), read(BOX_SCORE), read(BOX_PROFILE)
    fps = Fraction(scaling["fps"])
    require(scaling["frames"] == baseline["frames"] == profile["retired_frames"] == COUNT and fps == Fraction(30000, 1001) and
            baseline["fps"] == profile["fps"] == str(fps) and
            digest(source) == scaling["source_sha256"] == baseline["source_sha256"] and
            digest(ffmpeg) == scaling["ffmpeg_sha256"] == baseline["ffmpeg_sha256"] and
            digest(HERE / "scale_luma_q8.c") == scaling["software_filter_sha256"] and
            profile["source_sha256"] == scaling["box_nv12_sha256"] == baseline["scaler_output_sha256"] and
            digest(box_obu) == baseline["capture_sha256"] == profile["encoded_sha256"] and
            baseline["reference_graph"] == scaling["reference_graph"],
            "the original mixer, box control, reference scaling or tool identity differs")
    observed = verify_filtered(box, filtered, scaling)
    resources_file = output / "resources"
    resources = resources_file.read_text()
    require(re.search(r"^\s*Exit status: 0\s*$", resources, re.M) is not None,
            "the single q116 executable has not exited successfully")
    peak_rss = int(re.search(r"^\s*Maximum resident set size \(kbytes\): (\d+)\s*$", resources, re.M)[1])
    rows, tiles = checked_rows(output, COUNT, profile)
    capture = output / "camera.av1.obu"
    sizes = [row[1] for row in rows]
    encoded = capture.read_bytes()
    # Reconstitute the closed four-picture q116 Q8 reference with its original header.
    first_four = replace_sequence_prefix(encoded[:sum(sizes[:4])], sizes[:4], CANDIDATE_PREFIX, CONTROL_PREFIX)
    require(sha256(first_four).hexdigest() == scaling["q116_four_picture_rtl"]["variants"]["luma_q8"]["elementary_sha256"],
            "candidate first four Frame OBUs differ from the known Q8 RTL comparison")
    # This checks every emitted temporal delimiter/sequence/frame grouping and extent.
    replace_sequence_prefix(encoded, sizes, CANDIDATE_PREFIX, CANDIDATE_PREFIX)
    decoders = {codec: decoded_digest(ffmpeg, codec, capture, COUNT * FRAME_BYTES) for codec in ("libaom-av1", "libdav1d")}
    require(len(set(decoders.values())) == 1, "stock AV1 decoders disagree on filtered mixer reconstruction")
    scoring_check = checked_color_scoring(ffmpeg, source, output, fps, scaling["reference_graph"],
                                          {"box": (box_obu, [row["bytes"] for row in profile["packets"]]),
                                           "q8": (capture, sizes)})
    measured = streamed_score(ffmpeg, source, capture, output, fps, scaling["reference_graph"])
    require(measured["libvmaf_version"] == baseline["libvmaf_version"], "libvmaf version differs from the box reference")
    old_vmaf, new_vmaf = baseline["vmaf_end_to_end"], measured["vmaf"]
    max_cycles = max(row[3] for row in rows)
    result = {"scope": "Filtered mixer Q8 luma and box chroma through the exact a43436 q116 standalone encoder RTL",
              "physical_hardware": False, "base_id": BASE, "frames": COUNT, "fps": str(fps), "duration_seconds": float(COUNT / fps),
              "compiled_rtl_model_sha256": EXECUTABLE, "four_picture_model_receipt_sha256": MIXER_FOUR,
              "source_sha256": scaling["source_sha256"], "ffmpeg_sha256": scaling["ffmpeg_sha256"],
              "scaler_receipt_sha256": digest(SCALE), "filtered_input_sha256": observed,
              "baseline_box_receipt_sha256": digest(BOX_SCORE),
              "baseline_box_scope": "Previous complete 300-picture q116 box capture with the same independent Lanczos reference",
              "baseline_box_capture_sha256": baseline["capture_sha256"], "baseline_end_to_end_vmaf": old_vmaf,
              "reference_graph": scaling["reference_graph"], "vmaf_model": measured["vmaf_model"],
              "canonical_i420_comparison": scoring_check,
              "libvmaf_version": measured["libvmaf_version"], "p05_method": measured["p05_method"],
              "filtered_end_to_end_vmaf": new_vmaf,
              "filtered_minus_box_vmaf": {metric: new_vmaf[metric] - old_vmaf[metric] for metric in old_vmaf},
              "passes_mean_and_p05_floors": new_vmaf["mean"] >= baseline["end_to_end_mean_threshold"] and new_vmaf["p05"] >= baseline["end_to_end_p05_threshold"],
              "filtered_capture_sha256": digest(capture), "stock_decoder_i420_sha256": decoders,
              "filtered_elementary_bytes": len(encoded), "box_elementary_bytes": box_obu.stat().st_size,
              "filtered_elementary_mbps": float(len(encoded) * 8 * fps / COUNT / 1_000_000),
              "filter_output_peak_packet_bytes": max(sizes), "peak_tile_bytes": max(tile[2] for pair in tiles for tile in pair),
              "maximum_release_cycles": max_cycles, "cycles_inside_32_hz": 3_906_250 - max_cycles,
              "modeled_worst_encoder_fps_at_125_mhz": 125_000_000 / max_cycles,
              "encoder_peak_rss_kib": peak_rss, "encoder_resources_sha256": digest(resources_file),
              "packet_trace_sha256": digest(output / "packets.log"), "vmaf_log_sha256": digest(output / "vmaf.json"),
              "end_to_end_psnr_db_yuv": measured["pooled_psnr_db_yuv"], "end_to_end_ssim": measured["ssim"]}
    with (output / "result.json").open("x") as file:
        file.write(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("campaign", "source", "box_nv12", "box_obu", "filtered_nv12", "output", "ffmpeg"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--score-only", action="store_true", help="verify and score a completed replay from this exact binary")
    args = parser.parse_args()
    if not args.score_only:
        binary = model_binary(args.campaign)
        verify_filtered(args.box_nv12, args.filtered_nv12, read(SCALE))
        memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
        require(memory >= 12 * 1024 * 1024 and disk_usage(args.output.parent).free >= 8 * 1024**3 + 64 * 1024**2,
                "insufficient reserved memory or disk for the single external encoder replay")
        args.output.mkdir(mode=0o700)
        with (args.output / "packets.log").open("xb") as trace:
            subprocess.run(["/usr/bin/time", "-v", "-o", args.output / "resources", "nice", "-n", "17", binary,
                            args.filtered_nv12, args.output / "camera.av1.obu", str(COUNT), "38", "4"],
                           cwd=args.campaign / "paired/model-project", stdout=trace, stderr=subprocess.STDOUT, check=True)
    result = finish(args.campaign, args.source, args.box_nv12, args.box_obu, args.filtered_nv12, args.output, args.ffmpeg)
    print(json.dumps({key: result[key] for key in ("frames", "filtered_end_to_end_vmaf", "cycles_inside_32_hz")}))


if __name__ == "__main__":
    main()
