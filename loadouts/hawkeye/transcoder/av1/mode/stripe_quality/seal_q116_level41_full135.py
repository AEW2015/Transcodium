#!/usr/bin/env python3
"""Bind a completed Level 4.1 High native replay to the original camera and quality evidence."""

from argparse import ArgumentParser
from fractions import Fraction
import json
from pathlib import Path
from re import MULTILINE, findall

from compose_q116_f49_timing import FULL as F49_CONTROL, oracle_matches as f49_timing_oracle_matches
from compose_q116_local_controls import local_controls_oracle_matches
from replay_p1_wide_av1 import checked_full_clip
from replay_wide_av1_transport import digest
from stage_p1_wide_av1 import DECKS, HERE, canonical, paired_sources, sha
from stage_q116_level41_high import PREFIX_PROOF, checked_sequence_header
from stage_q116_local_fences import local_fence_oracle_matches


REFERENCE = HERE / "p1-q116-blackmagic-end-to-end-quality.json"
LOCAL_FENCE_CONTROL = HERE / "p1-q116-level41-high-full135-model-result.json"
COMPOSITION_CONTROL = HERE / "p1-q116-local-fences-full135-model-result.json"
PERIOD_NS = 31_250_000


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def checked_model_dataflow(project, bench):
    source = bench.read_text()
    upload = source.split("task automatic host_completion_part(", 1)[-1].split("endtask", 1)[0]
    capture = source.split("task automatic check_posted_bytes(", 1)[-1].split("endtask", 1)[0]
    require(source.count("fixture_inputs") == 4 and upload.count("fixture_inputs") == 2 and
            upload.count("rx_data = completion;") == 2 and
            "$fread(fixture_inputs,fd,seq*INPUT_STRIDE,input_bytes[seq])" in source and
            source.count("fixture_outputs") == 4 and capture.count("fixture_outputs") == 2 and
            "$fread(fixture_outputs,fd,seq*OUTPUT_STRIDE,output_bytes[seq])" in source and
            findall(r'\$fopen\(([^\n]+)\);', source) ==
            ['out, "wb"', '$sformatf("%s/input.prores",fixture_dir), "rb"',
             '$sformatf("%s/expected.obu",fixture_dir), "rb"'] and
            source.count("$fwrite(") == 1 and '$fwrite(capture_fd, "%c", packet_data[8*lane +: 8]);' in capture and
            "check_posted_bytes(offset, dwords, tx_data[39:32], 0, tx_data[255:128]);" in source and
            "check_posted_bytes(posted_offset, posted_dwords, posted_enables, 16, tx_data[127:0]);" in source,
            "the model must drive upload bytes from compressed ProRes and journal the observed DMA TX payload")

    instances = {
        "prores_av1_output_stage_shared.sv": ("prores_memory_av1_shared source (",),
        "prores_memory_av1_shared.sv": (
            "prores_memory_scale source (",
            "av1_camera_stripe_packet #(.FRAME_CAPACITY(131057)) stripe_encoder (",
        ),
        "prores_memory_scale.sv": (
            "prores_packet_ddr #(.PACKET_BASE(PACKET),.SURFACE0(HD0),.SURFACE1(HD1)) packet (",
        ),
        "prores_packet_ddr.sv": ("prores_frame_half_nv12 decoder (", "prores_half_nv12_bank2b writer ("),
        "prores_frame_half_nv12.sv": ("prores_frame_decode #(.OVERLAP(1'b1)) decode (", "prores_half_nv12_columns scale ("),
        "p1-stripe/av1_camera_stripe_packet.sv": ("av1_camera_buffered_packet #(.FRAME_CAPACITY(FRAME_CAPACITY)) packet (",),
    }
    rtl_sha = {}
    for filename, names in instances.items():
        rtl = project / "codec-rtl" / filename
        text = rtl.read_text()
        require(all(name in text for name in names), f"missing modeled FPGA data path instance in {filename}")
        rtl_sha[filename] = digest(rtl)
    return {"upload_fixture": "input.prores", "comparison_fixture": "expected.obu",
            "capture_origin": "observed PCIe TX payload", "codec_rtl_sha256": rtl_sha}


def checked_retirements(model, result, source_packets, frame_packets, timestamps):
    trace = model / "replay.log"
    log = trace.read_text()
    origin, = map(int, findall(r"^PRORES_DUPLEX_RELEASE_START ns=(\d+)$", log, flags=MULTILINE))
    uploads = findall(r"^PRORES_DUPLEX_UPLOADED sequence=(\d+) bytes=(\d+) ns=(\d+)$", log, flags=MULTILINE)
    retired = findall(r"^PRORES_DUPLEX_NATIVE_EXACT sequence=(\d+) bytes=(\d+) ns=(\d+)$", log, flags=MULTILINE)
    count = len(source_packets)
    require(log.count(f"HAWKEYE_PRORES_NATIVE_DUPLEX_EXACT frames={count} ") == 1 and
            [(int(sequence), int(size)) for sequence, size, _ in uploads] ==
            [(index, row["bytes"]) for index, row in enumerate(source_packets)] and
            [(int(sequence), int(size)) for sequence, size, _ in retired] ==
            [(index, row["bytes"]) for index, row in enumerate(frame_packets)],
            "the native transcript must show every original upload, output retirement and final pass")
    points = [[origin + index * PERIOD_NS, int(completion)] for index, (_, _, completion) in enumerate(retired)]
    require(points == result["release_and_completion_times_ns"] and
            all(0 <= done - released <= 50_000_000 for released, done in points) and
            max(done - released for released, done in points) == result["worst_release_to_host_ns"] and
            result["fps_first_to_last"] == (count - 1) * 1e9 / (points[-1][1] - points[0][1]) > 30,
            "the exact Level 4.1 High full replay did not satisfy every modeled cadence deadline")

    bench = model / "board_tb.sv"
    require(digest(bench) == result["model_testbench_sha256"] and
            "result.pts != fixture_pts[seq] || result.dts != fixture_dts[seq]" in bench.read_text(),
            "the completed testbench must check the original PTS and DTS at each retirement")
    header = model / "fixed_hevc_fixture.svh"
    source_header = header.read_text()
    for column, name in enumerate(("pts", "dts")):
        field, = findall(rf"^localparam logic \[63:0\] fixture_{name} \[{count}\] = '\{{([^\n]+)\}};",
                         source_header, flags=MULTILINE)
        require(list(map(int, findall(r"64'd(\d+)", field))) == [row[column] for row in timestamps],
                f"the compiled fixture {name.upper()} values differ from the original camera")

    stripes = []
    for index, (fence, (release, done)) in enumerate(zip(result["scaler_surface_fences"], points, strict=True)):
        times = fence["stripe_fence_ns"]
        require(fence["sequence_id"] == index and len(times) == 17 and times == sorted(set(times)) and
                release < times[0] < times[-1] < fence["complete_surface_ns"] < done,
                f"the completed Bank A scaler fences differ at picture {index}")
        stripes.extend(times)
    return {"trace_sha256": digest(trace), "testbench_sha256": result["model_testbench_sha256"],
            "fixture_header_sha256": digest(header), "original_timestamps_verified_at_retirement": True,
            "matched_scaler_stripe_fences": len(stripes)}


def local_control_receipt(identity):
    if f49_timing_oracle_matches(identity):
        return F49_CONTROL
    if local_fence_oracle_matches(identity):
        return LOCAL_FENCE_CONTROL
    if local_controls_oracle_matches(identity):
        return COMPOSITION_CONTROL
    return None


def compare_local_fence_control(identity, result, control_path):
    published_path = local_control_receipt(identity)
    require(published_path is not None, "the local-fence comparison requires a published Level 4.1 High parent replay")
    published = read(published_path)
    parent = read(control_path)
    require(identity["parent"] == parent["base_id"] == published["base_id"] and
            digest(control_path) == published["full_model_receipt_sha256"] and
            parent["physical_hardware"] is False,
            "the local-fence comparison requires the exact published Level 4.1 High parent replay")
    if published_path == F49_CONTROL:
        require(parent["candidate_preparation_sha256"] == published["paired_preparation_sha256"]["model-project"] and
                published["original_timestamps_verified_at_retirement"] and
                published["native_dataflow"]["capture_origin"] == "observed PCIe TX payload",
                "the f49 parent must bind the paired model, original timestamps and native transmit capture")
    content = ("capture_sha256", "captured_packet_bytes", "compressed_input_sha256", "expected_hd_nv12_sha256",
               "frames", "source_clip_sha256", "source_timestamps", "stock_decoder_i420_sha256",
               "submitted_packet_sha256")
    require(all(result[key] == parent[key] for key in content),
            "the local-fence replay differs from the parent packets, scaler bytes, decoders or timestamps")
    events = ("release_and_completion_times_ns", "scaler_surface_fences")
    return {"base_id": parent["base_id"], "result_sha256": digest(control_path),
            "published_receipt_sha256": digest(published_path), "matched_content_fields": list(content),
            "all_135_release_completion_and_stripe_fence_times_identical":
                all(result[key] == parent[key] for key in events)}


def seal(campaign, original_fixture, original_movie, *, local_fence_control=None):
    paired = campaign / "paired"
    base, _, _ = paired_sources(paired)
    profile = read(paired / "profile.json")
    identity = profile["source_identity"]
    require(base == profile["base_id"] == sha(canonical(identity)) and checked_sequence_header(identity) and
            profile["preparation_sha256"] == {deck: digest(paired / deck / "preparation.json") for deck in DECKS},
            "the full Level 4.1 High replay must use the exact authenticated fit and model pair")
    model = campaign / "full135"
    sealed_proof = campaign / "native-prepare-full135/model-proof.json"
    require(digest(sealed_proof) == digest(model / "model-proof.json"),
            "the replay driver did not reproduce the prepared original full-clip proof")
    result_path = model / "result.json"
    result = read(result_path)
    source, frames, timestamps, proof = checked_full_clip(profile, original_fixture, model / "capture.obu", received_level41=True)
    require(all(result.get(key) == value for key, value in proof.items()) and result["base_id"] == base and
            result["candidate_preparation_sha256"] == profile["preparation_sha256"]["model-project"] and
            result["frames"] == result["distinct_source_pictures"] == len(source) == 135 and
            result["physical_hardware"] is False and result["release_hz"] == 32 and result["misses_50ms"] == 0,
            "the completed native result does not bind the full Level 4.1 High AV1 capture")
    retirements = checked_retirements(model, result, source, frames, timestamps)
    native_dataflow = checked_model_dataflow(paired / "model-project", model / "board_tb.sv")

    if local_control_receipt(identity) is not None:
        require(local_fence_control is not None, "the local-fence replay requires the measured parent result")
    timing = {}
    if local_fence_control is not None:
        timing["timing_control"] = compare_local_fence_control(identity, result, local_fence_control)

    comparison = read(REFERENCE)
    prior = comparison["capture"]
    fps = Fraction(result["source_frame_rate"])
    require(comparison["source_sha256"] == result["source_clip_sha256"] == digest(original_movie) and
            comparison["source_time_base"] == result["source_time_base"] and comparison["presentation_fps"] == str(fps) and
            comparison["first_pts"] == timestamps[0][0] and comparison["last_pts"] == timestamps[-1][0] and
            prior["frames"] == len(frames) and prior["encoded_sha256"] == result["control_capture_sha256"] and
            prior["decoded_i420_sha256"] == result["stock_decoder_i420_sha256"] and
            comparison["encoder_only_vmaf_for_same_capture"] == result["vmaf"],
            "the previous quality scores require identical decoded pixels and original camera timestamps")

    return {"scope": "Full original Blackmagic ProRes LT to AV1 Level 4.1 High board-top RTL replay",
            "physical_hardware": False, "routed_timing": False, "base_id": base, "parent_base_id": identity["parent"],
            "paired_preparation_sha256": profile["preparation_sha256"], "full_model_receipt_sha256": digest(result_path),
            "prefix_proof_sha256": digest(PREFIX_PROOF), **retirements, **timing, "native_dataflow": native_dataflow,
            "source_clip_sha256": result["source_clip_sha256"], "demuxed_input_sha256": result["compressed_input_sha256"],
            "source_time_base": result["source_time_base"], "source_frame_rate": str(fps),
            "source_timestamps": timestamps, "submitted_packet_sha256": result["submitted_packet_sha256"],
            "release_hz": result["release_hz"], "release_and_completion_times_ns": result["release_and_completion_times_ns"],
            "fps_first_to_last": result["fps_first_to_last"], "worst_release_to_host_ns": result["worst_release_to_host_ns"],
            "misses_50ms": result["misses_50ms"], "frames": result["frames"], "capture_sha256": result["capture_sha256"],
            "captured_packet_bytes": result["captured_packet_bytes"], "encoded_packets": frames,
            "stock_decoder_i420_sha256": result["stock_decoder_i420_sha256"],
            "presentation_duration_seconds": float(len(frames) / fps),
            "quality": {"scope": "Existing quality scores bound by both stock decoder hashes and the original source timestamps",
                        "lanczos_source_comparison_sha256": digest(REFERENCE),
                        "reference_i420_sha256": comparison["reference_i420_sha256"],
                        "external_presentation_fps": str(fps), "vmaf_model": comparison["vmaf_model"],
                        "p05_method": comparison["p05_method"], "end_to_end_vmaf": prior["vmaf"],
                        "encoder_only_vmaf": result["vmaf"]}}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("campaign", "original_fixture", "original_movie", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--local-fence-control", type=Path, metavar="PARENT_RESULT_JSON")
    args = parser.parse_args()
    receipt = seal(args.campaign, args.original_fixture, args.original_movie,
                   local_fence_control=args.local_fence_control)
    with args.output.open("x") as writer:
        writer.write(json.dumps(receipt, indent=2) + "\n")
