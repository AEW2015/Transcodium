#!/usr/bin/env python3
"""Build a hash-checked index of the nine HawkEye transcode routes."""

import argparse
from fractions import Fraction
from functools import cache
from hashlib import file_digest, sha256
import json
from pathlib import Path
import os
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
CODEC = BUILD / "hawkeye-codec"
INTEGRATION = BUILD / "hawkeye-integration"
REFERENCE = BUILD / "hawkeye-reference" / "run3"
DONOR = ROOT.parent / "agilex5-hevc-av1"
INPUTS = ("prores", "avc", "hevc")
OUTPUTS = ("av1", "avc", "hevc")
ELEMENTARY = {"av1": ".obu", "avc": ".h264", "hevc": ".hevc"}
STAGES = ("software", "staged_rtl", "joined_rtl", "routed_persona", "board")
WIDTH, HEIGHT = 1920, 1080
Y_BYTES = WIDTH * HEIGHT
PICTURE_BYTES = Y_BYTES * 3 // 2
ROLE_NOTES = {
    "software": "Compressed input and newly encoded output entirely in software",
    "staged_rtl": "Restricted compressed RTL input and RTL output connected through a host-staged visible surface",
    "joined_rtl": "Compressed input and encoded output in one executed RTL model",
    "routed_persona": "Compatible fitted partial image for the target static base",
    "board": "Compressed-to-compressed replay on the physical HawkEye target",
}


def require(test, message):
    if not test:
        raise ValueError(message)


def match(actual, expected, label):
    require(actual == expected, f"{label}: expected {expected!r}, found {actual!r}")


def local(path):
    return os.path.relpath(path, ROOT)


@cache
def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def artifact(path, expected=None):
    path = Path(path).resolve()
    found = digest(path)
    if expected is not None:
        match(found, expected, f"{local(path)} SHA-256")
    return {"path": local(path), "sha256": found, "bytes": path.stat().st_size,
            "digest_status": "matched_recorded_hash" if expected is not None else "observed"}


def receipt(path):
    return json.loads(path.read_text()), artifact(path)


def surface(path, expected, frames, layout="i420"):
    proof = artifact(path, expected)
    match(proof["bytes"], frames * PICTURE_BYTES, f"{local(path)} surface bytes")
    return {**proof, "format": layout, "width": WIDTH, "height": HEIGHT, "frames": frames}


def command_input(command):
    return Path(command[command.index("-i") + 1])


def nv12_as_i420_digest(path, pictures):
    result = sha256()
    with path.open("rb") as stream:
        for _ in range(pictures):
            picture = stream.read(PICTURE_BYTES)
            match(len(picture), PICTURE_BYTES, f"{local(path)} visible frame length")
            result.update(picture[:Y_BYTES])
            chroma = picture[Y_BYTES:]
            result.update(chroma[0::2])
            result.update(chroma[1::2])
        require(not stream.read(1), f"{local(path)} contains extra surface data")
    return result.hexdigest()


def prefix_digest(path, size):
    with path.open("rb") as stream:
        selected = stream.read(size)
    match(len(selected), size, f"{local(path)} selected bytes")
    return sha256(selected).hexdigest()


def timestamp_schedule(rows, time_base, count):
    match(len(rows), count, "muxed picture count")
    tick = Fraction(time_base)
    for index, row in enumerate(rows):
        dts, pts, duration = (int(value) * tick for value in row)
        match((dts, pts, duration), (Fraction(index, 30), Fraction(index, 30), Fraction(1, 30)),
              f"muxed frame {index} DTS, PTS, duration")
    return {"time_base": str(tick), "dts_pts_duration": rows}


def decoder_agreement(recorded, files=None, expected_pixels=None):
    require(len(recorded) >= 2, "Expected at least two independent decoder digests")
    require(len(set(recorded.values())) == 1, f"Decoder digests disagree: {recorded}")
    if expected_pixels is not None:
        match(next(iter(recorded.values())), expected_pixels, "independent reconstruction")
    proof = {"recorded_sha256": recorded}
    if files:
        proof["rehash"] = {name: artifact(path, recorded[name]) for name, path in files.items()}
    return proof


def load_software(reference, repeat):
    current, current_receipt = receipt(reference / "result.json")
    prior, prior_receipt = receipt(repeat / "result.json")
    commands, commands_receipt = receipt(reference / "commands.json")
    inputs = {}
    for codec in INPUTS:
        values = current["inputs"][codec]
        match(values["file_sha256"], prior["inputs"][codec]["file_sha256"], f"repeat {codec} input")
        match(values["scaled_sha256"], prior["inputs"][codec]["scaled_sha256"], f"repeat {codec} surface")
        input_path = command_input(commands[f"decode-{codec}-input"])
        inputs[codec] = {"compressed": artifact(input_path, values["file_sha256"]), "stream": values["stream"],
                         "frame_types": values["frame_types"],
                         "normalized": surface(reference / f"{codec}-scaled.i420", values["scaled_sha256"], 6)}
        if "archived_manifest" in values:
            inputs[codec]["archived_manifest"] = artifact(values["archived_manifest"])
        if "generation_source" in values:
            origin = values["generation_source"]
            inputs[codec]["generation_source"] = artifact(origin["path"], origin["sha256"])
    return inputs, current, prior, [current_receipt, prior_receipt, commands_receipt]


def software_route(route, source, target, software, reference, repeat):
    inputs, current, prior, receipts = software
    variants = current["routes"][route]
    expected_modes = {"low-delay"} if target == "av1" else {"all-intra", "low-delay"}
    match(set(variants), expected_modes, f"{route} software modes")
    evidence = []
    for mode, run in variants.items():
        previous = prior["routes"][route][mode]
        stem = f"{route}-{mode}"
        muxed, raw = f"{stem}.mp4", stem + ELEMENTARY[target]
        match(run["file_sha256"], previous["file_sha256"], f"{stem} mux repeat")
        match(run["elementary_sha256"], previous["elementary_sha256"], f"{stem} elementary repeat")
        stream = run["stream"]
        match((stream["width"], stream["height"], stream["pix_fmt"]), (WIDTH, HEIGHT, "yuv420p"), stem)
        match(stream["codec_name"], "h264" if target == "avc" else target, f"{stem} codec")
        match(len(run["frame_types"]), 6, f"{stem} recorded decode count")
        match(run["keyframes"], list(range(0, 6, run["gop"])), f"{stem} key-frame arrangement")
        match(run["decoded_sha256"], previous["decoded_sha256"], f"{stem} reconstruction repeat")
        evidence.append({"variant": mode, "scope": "host software",
                         "receipt_files": receipts, "pictures": 6, "source": inputs[source],
                         "output": {"elementary": artifact(reference / raw, run["elementary_sha256"]),
                                    "muxed": artifact(reference / muxed, run["file_sha256"]),
                                    "repeat_elementary": artifact(repeat / raw, run["elementary_sha256"]),
                                    "repeat_muxed": artifact(repeat / muxed, run["file_sha256"]),
                                    "stream": stream, "frame_types": run["frame_types"],
                                    "timestamps": timestamp_schedule(run["dts_pts_duration"], stream["time_base"], 6),
                                    "recorded_bitrate_bps": run["bitrate_bits_per_second"],
                                    "recorded_psnr_yuv_db": run["psnr_yuv_db"],
                                    "reconstruction": decoder_agreement(run["decoded_sha256"])}})
    return evidence


def prores_source():
    directory = CODEC / "prores-for-avc"
    run, run_receipt = receipt(directory / "result.json")
    pcm, pcm_receipt = receipt(CODEC / "prores-to-avc-pcm/result.json")
    sidecar = DONOR / "work/prores/held-out-camera-15s/reference/manifest.json"
    manifest, manifest_receipt = receipt(sidecar)
    vid = DONOR / "work/prores/held-out-camera-15s/input.mov"
    elementary = sidecar.with_name("input.prores")
    pinned = [artifact(name, expected) for name, expected in run["input_fixtures_sha256"].items()]
    nv12 = directory / "capture.obu.nv12"
    normalized = surface(nv12, run["scaled_capture_sha256"], 6, "nv12")
    match(pcm["source_sha256"], normalized["sha256"], "ProRes staged NV12 boundary")
    i420 = CODEC / "prores-to-avc-pcm/fixture.i420"
    match(nv12_as_i420_digest(nv12, 6), pcm["fixture_sha256"], "NV12 → I420 stage conversion")
    return {"input_scope": "Held-out UHD ProRes 422 Standard, host MOV demux, RTL decode and scale",
            "compressed_container": artifact(vid, manifest["sha256"]["input.mov"]),
            "compressed": artifact(elementary, manifest["sha256"]["input.prores"]),
            "receipts": [run_receipt, pcm_receipt, manifest_receipt], "pinned_replay_inputs": pinned,
            "rtl_fenced_nv12": normalized, "normalized": surface(i420, pcm["fixture_sha256"], 6)}


def avc_source():
    directory = CODEC / "avc-intra-pcm-decode"
    run, run_receipt = receipt(directory / "result.json")
    encoder = CODEC / "avc-intra-pcm"
    encoded, encoder_receipt = receipt(encoder / "result.json")
    normalized = surface(directory / "rtl-decoded.i420", run["rtl_decoded_sha256"], 7)
    independent = surface(encoder / "decoded.i420", run["independent_decoded_sha256"], 7)
    match(normalized["sha256"], independent["sha256"], "AVC RTL decoder published surface")
    accepted = []
    combined = sha256()
    for index, job in enumerate(run["jobs"]):
        match(job["sequence"], index, "AVC decoder descriptor sequence")
        packet = directory / (job["case"] + ".h264")
        match(packet.stat().st_size, job["input_bytes"], f"{local(packet)} input bytes")
        if job["status"] == 0:
            accepted.append(artifact(packet))
            combined.update(packet.read_bytes())
    match(len(accepted), 7, "accepted AVC PCM pictures")
    match(combined.hexdigest(), encoded["elementary_sha256"], "audited accepted AUs vs full PCM encoder output")
    staged_dir = INTEGRATION / "staged-route-inputs"
    prefix, prefix_receipt = receipt(staged_dir / "avc-six.json")
    match((ROOT / prefix["source"]).resolve(), (directory / "rtl-decoded.i420").resolve(), "AVC staged prefix source")
    match(prefix["source_sha256"], normalized["sha256"], "AVC staged prefix source hash")
    match(prefix["frames"], 6, "AVC staged prefix picture count")
    match(prefix_digest(directory / "rtl-decoded.i420", 6 * PICTURE_BYTES), prefix["sha256"],
          "AVC staged prefix bytes")
    return {"input_scope": "Native 1080p Constrained Baseline IDR I_PCM with visible I420 handoff",
            "compressed": artifact(encoder / "capture.h264", encoded["elementary_sha256"]),
            "accepted_access_units": accepted, "accepted_access_unit_concat_sha256": combined.hexdigest(),
            "receipts": [run_receipt, encoder_receipt, prefix_receipt],
            "independent_decoded": independent, "full_normalized": normalized,
            "normalized": surface(staged_dir / "avc-six.i420", prefix["sha256"], 6)}


def hevc_source():
    directory = CODEC / "hevc-portable-first"
    run, run_receipt = receipt(directory / "result.json")
    source = DONOR / "work/3/heldout-preflight"
    manifest, manifest_receipt = receipt(source / "manifest.json")
    match(run["source_sha256"], manifest["sha256"]["input.hevc"], "HEVC joined camera source hash")
    match(run["camera_au"], list(range(6)), "HEVC selected access units")
    return {"input_scope": "First closed six-picture Main 8-bit 4:2:0 I/P camera GOP, one reference",
            "compressed": artifact(source / "input.hevc", run["source_sha256"]),
            "access_unit_indices": run["camera_au"],
            "decoded_uhd": artifact(directory / "published-ddr.yuv", run["matched_uhd_sha256"]),
            "receipts": [run_receipt, manifest_receipt],
            "normalized": surface(directory / "native-scaled.yuv", run["matched_hd_sha256"], 6)}


def avc_pcm_or_dc(directory, source):
    run, run_receipt = receipt(directory / "result.json")
    normalized = source["normalized"]
    if "fixture_sha256" in run:
        match(run["fixture_sha256"], normalized["sha256"], "AVC PCM encoder canonical I420")
        decoded = artifact(directory / "decoded.i420", run["independent_decoded_sha256"])
        match(decoded["sha256"], normalized["sha256"], "AVC PCM decoded reconstruction")
        elementary = artifact(directory / "capture.h264", run["elementary_sha256"])
        muxed = artifact(directory / "capture.mp4", run["muxed_mp4_sha256"])
        timing = timestamp_schedule(run["dts_pts_duration"], run["mux_time_base"], 6)
    else:
        match(run["source_sha256"], normalized["sha256"], "AVC DC encoder staged input")
        rtl = run["matched_outputs"]["rtl"]
        decoded = artifact(directory / "rtl-decoded.i420", rtl["decoded_sha256"])
        artifact(directory / "oracle.i420", decoded["sha256"])
        elementary = artifact(directory / "capture.h264", rtl["elementary_sha256"])
        artifact(directory / "oracle.h264", elementary["sha256"])
        muxed = artifact(directory / "capture.mp4", run["muxed_sha256"])
        timing = timestamp_schedule(run["mux_dts_pts_duration"], run["mux_time_base"], 6)
    match(len(run["frames"]), 6, "AVC staged picture count")
    return {"variant": directory.name, "scope": run["scope"], "pictures": 6, "receipt": run_receipt,
            "source": source, "output": {"elementary": elementary, "muxed": muxed,
                                         "decoded": decoded, "timestamps": timing}}


def hevc_pcm(directory, source):
    run, run_receipt = receipt(directory / "result.json")
    normalized = source["normalized"]
    match(run["input_sha256"], normalized["sha256"], "HEVC PCM encoder staged input")
    match(run["frames"], 6, "HEVC staged picture count")
    stream = run["metadata"]["streams"][0]
    match((stream["codec_name"], stream["width"], stream["height"]),
          ("hevc", WIDTH, HEIGHT), "HEVC muxed stream")
    rows = [[packet[key] for key in ("dts", "pts", "duration")] for packet in run["metadata"]["packets"]]
    return {"variant": directory.name, "scope": run["scope"], "sample_reader": run.get("sample_reader", "host CTU packing"),
            "pictures": 6, "receipt": run_receipt, "source": source,
            "output": {"elementary": artifact(directory / "capture.hevc", run["encoded_sha256"]),
                       "muxed": artifact(directory / "capture.mp4", run.get("muxed_sha256")),
                       "timestamps": timestamp_schedule(rows, stream["time_base"], 6),
                       "reconstruction": decoder_agreement(
                           run["reconstruction_sha256"], {"ffmpeg": directory / "decoded-ffmpeg.i420",
                                                          "libde265": directory / "decoded-de265.i420"},
                           normalized["sha256"])}}


def hevc_dc(directory, source):
    run, run_receipt = receipt(directory / "result.json")
    match(run["input_sha256"], source["normalized"]["sha256"], "HEVC DC encoder staged input")
    pictures = len(run["frames"])
    match(pictures, 6, "HEVC DC picture count")
    elementary = artifact(directory / "capture.hevc", run["capture_sha256"])
    oracle = artifact(directory / "oracle.hevc", elementary["sha256"])
    reconstruction = decoder_agreement(run["decoded_sha256"], {
        "ffmpeg": directory / "decoded-ffmpeg.i420", "libde265": directory / "decoded-libde265.i420"})
    reconstruction["oracle"] = artifact(directory / "oracle.i420", run["decoded_sha256"]["ffmpeg"])
    return {"variant": directory.name, "scope": run["scope"], "pictures": pictures, "receipt": run_receipt,
            "source": source, "output": {"elementary": elementary, "elementary_oracle": oracle,
                                         "muxed": artifact(directory / "capture.mp4"),
                                         "timestamps": timestamp_schedule(run["mux_pts_dts_duration_1_30000"],
                                                                          "1/30000", pictures),
                                         "reconstruction": reconstruction}}


def low_delay_output(directory, codec):
    run, run_receipt = receipt(directory / "result.json")
    published = [frame for frame in run["frames"] if frame["published"]]
    pictures = len(published)
    require(published and published[0]["slice"] == "IDR", f"{directory.name}: first publication is not IDR")
    require(any(frame["slice"] == "P" for frame in published), f"{directory.name}: no P publication")
    field_names = {
        "hevc": ("replay_input_sha256", "stream_sha256", "mux_sha256", "mux_pts_dts_duration_1_30000"),
        "avc": ("replay_source_sha256", "capture_sha256", "muxed_sha256", "mux_dts_pts_duration_1_30000"),
    }
    replay_key, stream_key, mux_key, pts_key = field_names[codec]
    raw = ELEMENTARY[codec]
    elementary = artifact(directory / ("capture" + raw), run[stream_key])
    match(sum(frame["bytes"] for frame in published), elementary["bytes"], "published low-delay bytes")
    output = {"elementary": elementary, "elementary_oracle": artifact(directory / ("oracle" + raw), elementary["sha256"]),
              "muxed": artifact(directory / "capture.mp4", run[mux_key]),
              "timestamps": timestamp_schedule(run[pts_key], "1/30000", pictures),
              "picture_types": [frame["slice"] for frame in published]}
    if codec == "hevc":
        output["reconstruction"] = decoder_agreement(run["decoded_sha256"], {
            "ffmpeg": directory / "decoded-ffmpeg.i420", "libde265": directory / "decoded-libde265.i420"})
        decoded_hash = run["decoded_sha256"]["ffmpeg"]
        output["skipped_ctus"] = sum(frame["skipped_ctus"] for frame in published)
    else:
        decoded_hash = run["decoded_sha256"]
        output["reconstruction"] = {"ffmpeg": artifact(directory / "decoded.i420", decoded_hash)}
        output["skipped_macroblocks"] = sum(frame["skipped_macroblocks"] for frame in published)
        if "openh264" in run:
            second = run["openh264"]
            match(second["decoded_sha256"], decoded_hash, "OpenH264 compatibility reconstruction")
            output["reconstruction"]["openh264"] = {
                "input_scope": second["scope"],
                "compatibility_input": artifact(directory / "openh264-level52.h264", second["file_sha256"]),
                "decoded": artifact(directory / "openh264-decoded.i420", decoded_hash)}
    output["reconstruction"]["oracle"] = surface(directory / "expected.i420", decoded_hash, pictures)
    return run, replay_key, {"variant": directory.name, "scope": run["scope"], "pictures": pictures,
                             "receipt": run_receipt, "output": output}


def staged_low_delay(directory, source, codec):
    run, replay_key, entry = low_delay_output(directory, codec)
    expected = source["normalized"]["sha256"]
    match(run["source_sha256"], expected, "low-delay camera derived source")
    match(run[replay_key], expected, "low-delay camera actual replay pixels")
    match(entry["output"]["reconstruction"]["oracle"]["sha256"], expected, "camera source and reconstruction")
    match(entry["pictures"], source["normalized"]["frames"], "low-delay camera picture count")
    recorded_input = (Path(run["commands"][1][1]) if codec == "avc" else
                      command_input(run["commands"]["template"]))
    return {**entry, "source": source, "receipt_input": surface(recorded_input, expected, entry["pictures"])}


def directed_low_delay(directory, source, codec):
    run, replay_key, entry = low_delay_output(directory, codec)
    match(run["source_sha256"], source["normalized"]["sha256"], "directed test source lineage")
    submitted = len(run["frames"])
    return {**entry, "source_surface": source["normalized"],
            "directed_replay_surface": surface(directory / "directed.i420", run[replay_key], submitted),
            "submitted_pictures": submitted, "unpublished_pictures": submitted - entry["pictures"],
            "evidence_scope": "Encoder backend on a modified directed surface fixture"}


def avc_directed_decode(encoder, directory):
    run, run_receipt = receipt(directory / "result.json")
    source = encoder["output"]["elementary"]
    match(run["encoder_capture_sha256"], source["sha256"], "AVC P-skip decoder input encoder receipt")
    accepted = [job for job in run["jobs"] if job["status"] == 0 and job["fenced"]]
    require(any(job["predicted"] and job["reference_samples"] for job in accepted), "No real AVC reference reuse")
    return {"variant": directory.name, "scope": run["scope"], "receipt": run_receipt, "source": source,
            "job_counts": {"total": len(run["jobs"]), "committed": len(accepted),
                           "rejected": sum(job["status"] != 0 for job in run["jobs"]),
                           "decoded_without_publication": sum(job["status"] == 0 and not job["fenced"]
                                                              for job in run["jobs"])},
            "decoded": artifact(directory / "rtl-decoded.i420", run["combined_visible_sha256"]),
            "oracle": artifact(directory / "expected.i420", run["combined_visible_sha256"]),
            "evidence_scope": "Decoder backend on the directed AVC encoder output and fault cases"}


def avc_low_delay_source(encoder):
    directory = INTEGRATION / "avc-low-delay-route-six"
    run, run_receipt = receipt(directory / "result.json")
    encoded = encoder["output"]["elementary"]
    match(run["encoder_capture_sha256"], encoded["sha256"], "AVC IDR/P route input vs encoder output")
    match(len(run["jobs"]), 6, "AVC IDR/P submitted pictures")
    match([job["oracle_index"] for job in run["jobs"]], list(range(6)), "AVC IDR/P oracle order")
    match([job["predicted"] for job in run["jobs"]], [False] + [True] * 5, "AVC IDR/P input types")
    packets, concatenated = [], sha256()
    for job in run["jobs"]:
        require(job["status"] == 0 and job["fenced"], f"AVC IDR/P input job {job['case']} failed")
        path = directory / (job["case"] + ".h264")
        proof = artifact(path)
        match(proof["bytes"], job["input_bytes"], f"{job['case']} input bytes")
        packets.append(proof)
        concatenated.update(path.read_bytes())
    match(concatenated.hexdigest(), encoded["sha256"], "AVC IDR/P accepted AUs vs encoder output")
    output = run["combined_visible_sha256"]
    match(output, encoder["output"]["reconstruction"]["oracle"]["sha256"], "AVC IDR/P decode vs encoded reconstruction")
    return {"input_scope": run["scope"], "compressed": encoded, "accepted_access_units": packets,
            "accepted_access_unit_concat_sha256": concatenated.hexdigest(),
            "receipts": [run_receipt, encoder["receipt"]], "compressed_generation_source": encoder["source"],
            "independent_decoded": surface(directory / "expected.i420", output, 6),
            "normalized": surface(directory / "rtl-decoded.i420", output, 6)}


def avc_to_av1(source, directory):
    run, run_receipt = receipt(directory / "result.json")
    normalized = source["normalized"]
    match(run["input_i420_sha256"], normalized["sha256"], "staged AVC → AV1 boundary")
    match(run["frames"], normalized["frames"], "staged AVC → AV1 frame count")
    match(run["geometry"], [WIDTH, HEIGHT], "AV1 staged output dimensions")
    return {"variant": directory.name, "scope": run["scope"], "pictures": run["frames"], "receipt": run_receipt,
            "source": {**source, "normalized": normalized}, "output": {
                "elementary": artifact(directory / "hardware.obu", run["obu_sha256"]),
                "reconstruction": decoder_agreement(
                    run["stock_decoder_sha256"], {"libdav1d": directory / "libdav1d.i420",
                                                  "libaom-av1": directory / "libaom-av1.i420"},
                    run["rtl_reconstruction_sha256"]),
                "rtl_reconstruction": artifact(directory / "reconstruction.i420", run["rtl_reconstruction_sha256"])}}


def prores_case_table(path, pins):
    cases = []
    packets, surfaces = set(), set()
    for line in path.read_text().splitlines():
        label, packet_name, start, count, surface_name, offset, output_bytes = line.split()
        packet, normalized = Path(packet_name), Path(surface_name)
        packets.add(packet)
        surfaces.add(normalized)
        for filename, beginning, size in ((packet, int(start), int(count)),
                                          (normalized, int(offset), PICTURE_BYTES)):
            require(0 <= beginning and 0 < size <= filename.stat().st_size - beginning,
                    f"Out-of-range case extent at {label} in {local(path)}")
        cases.append({"label": label, "packet_offset": int(start), "packet_bytes": int(count),
                      "surface_offset": int(offset), "expected_av1_bytes": int(output_bytes)})
    match(len(cases), 6, "ProRes case-table picture count")
    match([c["label"] for c in cases], [f"camera_{i}" for i in range(6)], "ProRes fixture order")
    return {"table": artifact(path, pins[str(path)]), "ranges": cases,
            "compressed": [artifact(p, pins[str(p)]) for p in sorted(packets)],
            "normalized_oracles": [artifact(p, pins[str(p)]) for p in sorted(surfaces)]}


def prores_joined(directory):
    run, run_receipt = receipt(directory / "result.json")
    command, command_receipt = receipt(directory / "command.json")
    case_path = Path(command[1])
    pins = run.get("input_fixtures_sha256")
    if pins is None:
        detail = CODEC / "detail-full"
        artifact(detail / "result.json", run["fixture_manifest_sha256"])
        manifest = detail / "reference/manifest.json"
        fixture, _ = receipt(manifest)
        pins = {str(case_path): run["case_table_sha256"],
                str(manifest.with_name("input.prores")): fixture["sha256"]["input.prores"],
                str(detail / "scaled.nv12"): run["scaled_nv12_sha256"]}
    fixture_proof = prores_case_table(case_path, pins)
    capture = run["capture"]
    require(all(run["events"][f"camera_{i}"]["native_fences"] == 1 for i in range(6)),
            f"{directory.name}: expected one host fence per frame")
    match(sum(frame["expected_av1_bytes"] for frame in fixture_proof["ranges"]), capture["bytes"],
          "ProRes output sizes against oracle cases")
    return {"variant": directory.name, "scope": run["scope"], "pictures": 6, "receipt": run_receipt,
            "command_receipt": command_receipt, "source": fixture_proof, "clocks_mhz": run["clocks_mhz"],
            "recorded_worst_interval_ms": run["worst_intervals_ms"],
            "output": {"elementary": artifact(directory / "capture.obu", capture["sha256"]),
                       "elementary_oracle": artifact(command[2], capture["sha256"]),
                       "reconstruction": decoder_agreement(capture["decoders"])}}


def hevc_camera_joined(directory, source):
    run, run_receipt = receipt(directory / "result.json")
    match(run["source_sha256"], source["compressed"]["sha256"], "HEVC camera joined source")
    picture_indices = run["camera_au"]
    match(len(picture_indices), 6, "HEVC camera joined picture count")
    return {"variant": directory.name, "scope": "Portable restricted HEVC decoder and AV1 DDR egress",
            "pictures": 6, "receipt": run_receipt, "source": source["compressed"],
            "input_access_unit_indices": picture_indices,
            "normalized_rtl_output": surface(directory / "native-scaled.yuv", run["matched_hd_sha256"], 6),
            "output": {"elementary": artifact(directory / "camera.obu", run["av1_sha256"]),
                       "reconstruction": decoder_agreement(run["stock_av1_decoder_sha256"], {
                           "libdav1d": directory / "libdav1d.i420", "libaom-av1": directory / "libaom-av1.i420"})}}


def hevc_synthetic_joined():
    directory = INTEGRATION / "hevc-lane-full-synthetic"
    run, run_receipt = receipt(directory / "result.json")
    files = [artifact(name, expected) for name, expected in run["input_sha256"].items()]
    match(run["pictures"], 15, "HEVC synthetic joined picture count")
    match(run["capture_sha256"], run["oracle_sha256"], "HEVC synthetic output oracle")
    return {"variant": directory.name, "scope": run["scope"], "pictures": run["pictures"],
            "receipts": [run_receipt], "source_files": files, "codec_mhz": run["codec_mhz"],
            "memory_mhz": run["memory_mhz"], "output": {
                "elementary": artifact(directory / "capture.obu", run["capture_sha256"]),
                "reconstruction": decoder_agreement(run["decoders"])}}


def prores_shared_joined(directory, single_stream_by_fixture):
    run, run_receipt = receipt(directory / "result.json")
    streams = []
    for i, name in enumerate(("A", "B")):
        case = Path(run["fixture_paths"][i])
        expected = single_stream_by_fixture[local(case)]
        replayed = [frame for frame in run["frames"] if frame["stream"] == i]
        match(len(replayed), 6, "shared ProRes stream picture count")
        match([frame["sequence"] for frame in replayed], list(range(6)), "shared ProRes sequence order")
        require(all(f["publication_cycle"] < f["completion_cycle"] for f in replayed),
                "Shared ProRes completion precedes its publication fence")
        late = sum(frame["completion_cycle"] > frame["deadline_cycle"] for frame in replayed)
        match(late, run["per_stream"][name]["late_pictures"], "shared ProRes deadline accounting")
        bitstream = run["capture_sha256"][name]
        match(bitstream, expected["output"]["elementary"]["sha256"], "shared ProRes vs isolated bitstream")
        streams.append({"stream": name, "fixture": expected["source"], "pictures": 6,
                        "performance": run["per_stream"][name],
                        "output": {"elementary": artifact(directory / f"{name}.obu", bitstream),
                                   "reconstruction": decoder_agreement(run["decoders_sha256"][name], {
                                       decoder: directory / f"{name}-{decoder}.i420"
                                       for decoder in ("libdav1d", "libaom-av1")})}})
    return {"variant": directory.parent.name, "scope": run["scope"], "pictures": 12, "receipt": run_receipt,
            "architecture": run.get("architecture"), "clocks_mhz": run["clocks_mhz"],
            "target_arrival_fps_per_stream": run["rate_per_stream"],
            "playout_offset_ms": run["playout_offset_ms"],
            "recorded_aggregate_completion_fps": run["aggregate_inter_completion_pictures_per_second"],
            "streams": streams}


def board_preflight():
    directory = BUILD / "hawkeye-sfp/live-sram-only/20261206T171014Z"
    log = directory / "campaign.log"
    text = log.read_text()
    images = [artifact(ROOT.parent / path.removeprefix("/workspace/"), image_hash)
              for image_hash, path in re.findall(r"^IMAGE_SHA256 ([0-9a-f]{64}) (/workspace/\S+)$", text, re.M)]
    match(len(images), 2, "standalone SFP and restored native SRAM images")
    clock = re.search(r"^SFP_GCK0_REFERENCE pin=W24 frequency_hz=(\d+)$", text, re.M)
    require(clock is not None, "W24 reference clock receipt missing")
    port_samples = {}
    for port in ("J17", "J18"):
        samples = re.findall(rf"\b{port}=0x([0-9A-Fa-f]{{4}})\b", text)
        match(len(samples), 50, f"{port} live SFP sample count")
        match(set(int(sample, 16) for sample in samples), {0xBBF0}, f"{port} live SFP status")
        port_samples[port] = {"checked_frame_status_samples": 50, "observed_status": "0xBBF0"}
    require("SFP_FIRST_ERROR J17=00000000000000000000 J18=00000000000000000000" in text,
            "SFP sticky first-error capture changed")
    match(text.count("NATIVE_L0_X8_READY 30/30"), 2, "native SFP campaign preflight and restored L0")
    farm_before = artifact(directory / "farm-before.log")
    farm_after = artifact(directory / "farm-after.log", farm_before["sha256"])
    require("device 0xa149" in (directory / "farm-after.log").read_text(), "Farm HawkEye endpoint not shown")
    return {"scope": "Standalone SRAM SFP+ and PCIe restoration preflight",
            "receipt": artifact(log), "farm_before": farm_before, "farm_after": farm_after,
            "image_files": images, "ports": port_samples, "w24_reference_hz": int(clock[1]),
            "note": "Coverage is limited to link and checked-frame status diagnostics."}


def lineage_crosscheck(source, software_source, codec):
    staged = source["normalized"]["sha256"]
    reference = software_source["normalized"]["sha256"]
    if codec == "avc":
        require(staged != reference, "AVC software/staged fixture distinction changed")
        return {"scope": "Software uses UHD stock CAVLC IDR/P. Staged RTL uses native 1080p I_PCM IDR and PCM-coded IDR/P fixtures.",
                "software_i420_sha256": reference, "rtl_i420_sha256": staged, "same_normalized_bytes": False}
    match(staged, reference, f"{codec} software and staged I420")
    return {"software_i420_sha256": reference, "rtl_i420_sha256": staged, "same_normalized_bytes": True}


def build_index(reference, repeat):
    index = {"schema_version": 1, "target": "Gidel HawkEye 5B23 / 10AX048E4F29E3SG",
             "semantics": ROLE_NOTES, "artifact_paths_relative_to": "HawkEye worktree",
             "routes": {f"{source}-to-{target}": {
                 "input": source, "output": target,
                 **{stage: {"status": "no_evidence", "runs": []} for stage in STAGES}}
                 for source in INPUTS for target in OUTPUTS},
             "input_lineage": {}, "backend_diagnostics": [], "verification_issues": []}
    issues = index["verification_issues"]

    def check(label, build, *args):
        try:
            return build(*args)
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            issues.append({"scope": label, "problem": str(error)})
            return None

    def add(route, stage, verify, *args, multiple=False):
        field = index["routes"][route][stage]
        result = check(route + "/" + stage, verify, *args)
        if result is None:
            field["status"] = "verified_with_issues" if field["runs"] else "verification_issue"
        else:
            field["runs"].extend(result if multiple else [result])
            field["status"] = ("verified" if field["status"] in ("no_evidence", "verified")
                               else "verified_with_issues")
        return result

    software = check("software reference receipts", load_software, reference, repeat)
    sources = {codec: check(codec + " staged source", reader)
               for codec, reader in zip(INPUTS, (prores_source, avc_source, hevc_source), strict=True)}
    if software:
        for route, values in index["routes"].items():
            add(route, "software", software_route, route, values["input"], values["output"],
                software, reference, repeat, multiple=True)
        for codec, staged in sources.items():
            if staged:
                index["input_lineage"][codec] = check(codec + " normalized lineage", lineage_crosscheck,
                                                       staged, software[0][codec], codec)

    staged_routes = (
        ("prores-to-avc", avc_pcm_or_dc, CODEC / "prores-to-avc-pcm"),
        ("prores-to-avc", avc_pcm_or_dc, CODEC / "avc-intra-dc-audit"),
        ("prores-to-hevc", hevc_pcm, INTEGRATION / "prores-to-hevc"),
        ("prores-to-hevc", hevc_pcm, INTEGRATION / "prores-to-hevc-rtl-reader"),
        ("prores-to-hevc", hevc_dc, INTEGRATION / "hevc-intra-dc-camera-v3"),
        ("avc-to-avc", avc_pcm_or_dc, INTEGRATION / "avc-to-avc"),
        ("avc-to-hevc", hevc_pcm, INTEGRATION / "avc-to-hevc"),
        ("hevc-to-avc", avc_pcm_or_dc, INTEGRATION / "hevc-to-avc"),
        ("hevc-to-hevc", hevc_pcm, INTEGRATION / "hevc-to-hevc"),
    )
    for route, build, directory in staged_routes:
        source = sources[route.split("-to-")[0]]
        if source:
            add(route, "staged_rtl", build, directory, source)
    if sources["avc"]:
        pcm = sources["avc"]
        add("avc-to-av1", "staged_rtl", avc_to_av1, {**pcm, "normalized": pcm["full_normalized"]},
            CODEC / "avc-pcm-to-av1")
        encoder = add("avc-to-avc", "staged_rtl", staged_low_delay, INTEGRATION / "avc-low-delay-live-camera",
                      pcm, "avc")
        if encoder:
            low_delay = check("AVC IDR/P staged source", avc_low_delay_source, encoder)
            if low_delay:
                add("avc-to-av1", "staged_rtl", avc_to_av1, low_delay, INTEGRATION / "avc-low-delay-to-av1")
                add("avc-to-avc", "staged_rtl", staged_low_delay, INTEGRATION / "avc-low-delay-to-avc",
                    low_delay, "avc")
                add("avc-to-hevc", "staged_rtl", staged_low_delay, INTEGRATION / "avc-low-delay-to-hevc",
                    low_delay, "hevc")
        directed_avc = check("AVC low-delay directed encoder", directed_low_delay,
                             INTEGRATION / "avc-low-delay-opens", sources["avc"], "avc")
        if directed_avc:
            index["backend_diagnostics"].append(directed_avc)
            for name in ("avc-low-delay-decode", "avc-low-delay-decode-preserve"):
                directory = INTEGRATION / name
                if (directory / "result.json").is_file():
                    decoder = check(name, avc_directed_decode, directed_avc, directory)
                    if decoder:
                        index["backend_diagnostics"].append(decoder)
    if sources["prores"]:
        add("prores-to-avc", "staged_rtl", staged_low_delay, INTEGRATION / "prores-to-avc-low-delay",
            sources["prores"], "avc")
        add("prores-to-hevc", "staged_rtl", staged_low_delay, INTEGRATION / "hevc-low-delay-camera",
            sources["prores"], "hevc")
        directed_hevc = check("HEVC low-delay directed encoder", directed_low_delay,
                              INTEGRATION / "hevc-low-delay-directed", sources["prores"], "hevc")
        if directed_hevc:
            index["backend_diagnostics"].append(directed_hevc)
    if sources["hevc"]:
        for codec in ("avc", "hevc"):
            route = f"hevc-to-{codec}"
            add(route, "staged_rtl", staged_low_delay, INTEGRATION / f"{route}-low-delay",
                sources["hevc"], codec)

    prores_joined_runs = {}
    for name in ("skip-headers-original-125", "skip-headers-held-out-125",
                 "four-workers-original-125", "four-workers-held-out-125", "four-workers-detail-125"):
        run = add("prores-to-av1", "joined_rtl", prores_joined, INTEGRATION / name)
        if run:
            prores_joined_runs[run["source"]["table"]["path"]] = run
    for name in ("prores-shared-skip-125-camera-40", "prores-shared-native-asym-125-detail-40-verified"):
        add("prores-to-av1", "joined_rtl", prores_shared_joined, CODEC / name / "normal", prores_joined_runs)
    if sources["hevc"]:
        for name in ("hevc-portable-first", "hevc-portable-second"):
            add("hevc-to-av1", "joined_rtl", hevc_camera_joined, CODEC / name, sources["hevc"])
    add("hevc-to-av1", "joined_rtl", hevc_synthetic_joined)
    index["board_preflight"] = check("standalone SFP and native PCIe restoration", board_preflight)
    index["summary"] = {stage: sum(bool(row[stage]["runs"]) for row in index["routes"].values()) for stage in STAGES}
    index["summary"]["software_and_rtl"] = sum(
        bool(row["software"]["runs"] and (row["staged_rtl"]["runs"] or row["joined_rtl"]["runs"]))
        for row in index["routes"].values())
    index["starter_worktree_head"] = subprocess.check_output(
        ["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip()
    index["indexer"] = artifact(Path(__file__))
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=INTEGRATION / "route-matrix.json")
    parser.add_argument("--software", type=Path, default=REFERENCE)
    parser.add_argument("--software-repeat", type=Path, default=REFERENCE.with_name("run2"))
    args = parser.parse_args()
    result = build_index(args.software.resolve(), args.software_repeat.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=args.output.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            json.dump(result, stream, indent=2)
            stream.write("\n")
            stream.close()
            pending.replace(args.output)
        finally:
            pending.unlink(missing_ok=True)
    print(args.output)
    for issue in result["verification_issues"]:
        print(f"{issue['scope']}: {issue['problem']}", file=sys.stderr)
    return bool(result["verification_issues"])


if __name__ == "__main__":
    sys.exit(main())
