#!/usr/bin/env python3
"""Verify a bounded HawkEye ProRes LT native capture and both stock decodes."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from struct import Struct
import subprocess
from tempfile import TemporaryDirectory

from camera_native_farm import (COMPACT_WIDE_AV1_VARIANTS, FULL_CLIP_COMMAND_SECONDS, FULL_CLIP_PICTURES,
                                SUSTAINED_WIDE_AV1_VARIANTS, WIDE_AV1_Q116_FULL, WIDE_AV1_Q116_SUSTAINED,
                                WIDE_AV1_VARIANTS, fixed_release_count)
from native_dma.slots.host.farm_duplex_capture import (BDF, INSPECT_PREFIXES, KERNEL_RELEASE,
                                                        classify_transport, transcript_outcome, transport_markers)
from prepare_prores_camera_input import digest
from prepare_prores_camera_native import FPS, require
from verify_paced_trace import NS_PER_SECOND, score


AV1_HEADER, AV1_ROW = Struct("<8sIIQQ"), Struct("<II4Q")
PCM_HEADER, PCM_ROW = Struct("<8sIIIIIQQII32s"), Struct("<IIIII5Q32s")
TIMING_CHECKS = ("Setup", "Hold", "Recovery", "Removal", "Minimum Pulse Width")
RESTORE_MARKERS = {"HAWKEYE_CODEC_PAYLOAD_EXACT", "RESTORE_NATIVE_SRAM_LINK_PASS",
                   "SI5338_ORIGINAL_PROFILE_RESTORED", "SIMULTANEOUS_LINK_GOOD_SAMPLES 50/50"}
OUTPUT_SIZE = [1920, 1080]
I420_BYTES = 1920 * 1080 * 3 // 2


def physical_identity(host, capture, capture_sha, image, timing, named_audit, module, campaign, farm_log, farm_exit):
    image_sha, timing_sha, module_sha = map(digest, (image, timing, module))
    timing_record = json.loads(timing.read_text())
    named_record = json.loads(named_audit.read_text())
    summary = image.with_suffix(".sta.summary")
    require(timing_record["routed_timing_pass"] is True and timing_record["named_timing_pass"] is True and
            timing_record["named_audit_sha256"] == digest(named_audit) and timing_record["base_id"] == host["base_id"] and
            timing_record["sof_sha256"] == image_sha and timing_record["sta_summary_sha256"] == digest(summary),
            "timing and image identities differ from the staged route")
    require(named_record["base_id"] == host["base_id"] and named_record["sof_sha256"] == image_sha and
            named_record["routed_timing_pass"] is True and named_record["named_timing_pass"] is True and
            named_record["routed_summary_sha256"] == timing_record["global_audit_sha256"],
            "the named timing results do not match the fitted image")
    summary_text = summary.read_text()
    for check in TIMING_CHECKS:
        slack = re.findall(rf"^Type\s+: {check} '[^']+'\nSlack\s+: (-?\d+\.\d+)", summary_text, re.M)
        require(slack and min(map(float, slack)) >= 0, f"the image fails routed {check}")
    campaign_log = campaign / "campaign.log"
    campaign_text = campaign_log.read_text()
    lines = campaign_text.splitlines()
    require(RESTORE_MARKERS <= set(lines) and "SRAM_PROGRAM_PASS codec-base" in lines and
            (campaign / "farm-before.log").read_bytes() == (campaign / "farm-after.log").read_bytes(),
            "programmed image, farm or board restoration evidence differs")
    pinned, = [index for index, line in enumerate(lines) if line.startswith(f"ARTIFACT_SHA256 {image_sha} ")]
    require(pinned < lines.index("SRAM_PROGRAM_PASS codec-base") < lines.index("HAWKEYE_CODEC_PAYLOAD_EXACT"),
            "the pinned image, successful SRAM programming and exact capture appear out of order")
    programmer_log = campaign / "codec-base.program.log"
    require(re.search(r"JTAG ID code 0x02E240DD[\s\S]*Configuration succeeded[\s\S]*Successfully performed operation\(s\)",
                      programmer_log.read_text()), "the programmer did not confirm the exact HawkEye JTAG operation")
    require(capture.parent.resolve() == farm_exit.parent.resolve() == farm_log.parent.resolve() == campaign.resolve(),
            "capture and farm receipt must be from the same campaign directory")
    log = farm_log.read_text()
    require(farm_exit.read_text().strip() == "0" and classify_transport(log, 0, image_sha) == "payload_pass",
            "the native transport lacks exact delivery and safe retirement evidence")
    lines, safe, passed = transport_markers(log)
    _, replay = passed[0]
    kernel = [line for line in lines[:safe[0][0]] if any(marker in line for marker in INSPECT_PREFIXES)]
    seconds = host["duration_seconds"]
    release_count = fixed_release_count(host)
    require(transcript_outcome(kernel, BDF, capture.stat().st_size, seconds, release_count=release_count)[2] and
            (release_count is None or timing_record.get("release_count") == replay.get("release_count") == release_count),
            "the farm kernel transcript lacks the expected exact capture and terminal fence")
    builds = re.findall(r"^\s*Build ID: ([a-f0-9]+)\s*$",
                        subprocess.check_output(["readelf", "-n", module], text=True, timeout=20), re.M)
    require(len(builds) == 1 and all(replay.get(key) == value for key, value in {
        "base_id": host["base_id"], "kernel_release": KERNEL_RELEASE, "sof_sha256": image_sha,
        "routed_timing_receipt_sha256": timing_sha, "routed_timing_pass": True, "module_sha256": module_sha,
        "module_build_id": builds[0], "firmware_sha256": host["sources"][Path(host["firmware"]).name],
        "seconds": seconds, "bytes": capture.stat().st_size, "capture_sha256": capture_sha,
    }.items()), "farm log does not bind the capture, fitted image, module and exact camera firmware")
    return {"physical_hardware": True, "transport": "pcie-dma", "routed_timing_pass": True,
            "base_id": host["base_id"], "before_after_preflight_sha256": digest(campaign / "farm-before.log"),
            "restored": True, "image_sha256": image_sha, "timing_receipt_sha256": timing_sha,
            "named_audit_sha256": timing_record["named_audit_sha256"], "programmer_log_sha256": digest(programmer_log),
            "module_sha256": module_sha, "module_build_id": builds[0], "farm_log_sha256": digest(farm_log),
            "campaign_sha256": digest(campaign_log)}


def capture_rows(capture, host, frames, compact):
    group = len(frames)
    frame_count = host["release_count"]
    group_bytes = sum(frame["output_bytes"] for frame in frames)
    header, row = (PCM_HEADER, PCM_ROW) if compact else (AV1_HEADER, AV1_ROW)
    expected_bytes = header.size + frame_count * row.size + group_bytes * (1 if compact else frame_count // group)
    require(capture.stat().st_size == expected_bytes, "capture byte count differs from the fixed replay")
    raw = memoryview(capture.read_bytes())
    if compact:
        magic, fps, count, pictures, persona, generation, start, drained, epoch, outstanding, fixture = header.unpack_from(raw)
        require((magic, fps, count, pictures, persona, generation, epoch, outstanding, fixture.hex()) ==
                (b"HWPPCM01", FPS, frame_count, group, host["persona_id"], 1, 0, 0, host["manifest_sha256"]),
                "compact capture metadata differs from the fixed firmware and route")
    else:
        magic, count, pictures, start, drained = header.unpack_from(raw)
        require((magic, count, pictures) == (b"HWPTR001", frame_count, group), "AV1 capture metadata differs")
    require(0 < start < drained, "invalid capture time range")

    cursor = header.size
    retained_cursor = cursor + frame_count * row.size
    retained, trace = [], []
    retired = [start, start]
    for sequence in range(frame_count):
        index = sequence % group
        slot = sequence % len(retired)
        frame = frames[index]
        release = start + sequence * NS_PER_SECOND // FPS
        observation = row.unpack_from(raw, cursor)
        cursor += row.size
        if compact:
            tag, fixture_index, generation, epoch, size, recorded_release, upload, submit, fence, done, oracle = observation
            require((fixture_index, generation, epoch, recorded_release, oracle.hex()) ==
                    (index, 1, 0, release, frame["output_sha256"]), f"compact journal row differs at picture {sequence}")
            if sequence < group:
                packet = raw[retained_cursor:retained_cursor + size]
                retained_cursor += size
        else:
            tag, size, upload, submit, fence, done = observation
            packet = raw[cursor:cursor + size]
            cursor += size
        require(tag == sequence and size == frame["output_bytes"] and upload >= retired[slot],
                f"frame size, ordering or slot ownership differs at picture {sequence}")
        if not compact or sequence < group:
            require(sha256(packet).hexdigest() == frame["output_sha256"], f"encoded bytes differ at picture {sequence}")
            if sequence < group:
                retained.append(packet)
        retired[slot] = done
        trace.append({**frame, "sequence": sequence, "pts": sequence, "dts": sequence,
                      "scheduled_release_ns": release, "uploaded_ns": upload,
                      "submitted_ns": submit, "fenced_ns": fence, "host_complete_ns": done})
    require((retained_cursor if compact else cursor) == len(raw), "capture extent or trailing bytes differ")
    encoded = b"".join(retained)
    require(sha256(encoded).hexdigest() == host["capture_sha256"], "captured group does not match the model bytes")
    return start, drained, trace, encoded, sha256(raw).hexdigest()


def y4m_digest(path, group):
    checksum = sha256()
    with path.open("rb") as stream:
        tag, *parameters = stream.readline().split()
        require(tag == b"YUV4MPEG2" and {b"W1920", b"H1080"} <= set(parameters),
                "the stock decoder reported a different visible geometry")
        for _ in range(group):
            require(stream.readline().split()[0:1] == [b"FRAME"], "the stock decoder omitted a picture")
            picture = stream.read(I420_BYTES)
            require(len(picture) == I420_BYTES, "the stock decoder returned a short I420 picture")
            checksum.update(picture)
        require(not stream.read(1), "the stock decoder returned more pictures than the expected group")
    return checksum.hexdigest()


def stock_decodes(encoded, output, persona, group, reference, ffmpeg, dec265):
    container = "hevc" if persona == 4 else "obu"
    if persona == 4:
        require(dec265 is not None, "the HEVC capture also requires stock dec265")
    with TemporaryDirectory(prefix="hawkeye-camera-capture-", dir=output.parent) as temporary:
        saved = Path(temporary) / f"capture.{container}"
        saved.write_bytes(encoded)
        observed = {}
        for decoder, expected in reference.items():
            raw = Path(temporary) / f"{decoder}.yuv"
            if decoder == "libde265":
                command = [dec265, "-q", "-t", "1", "-o", raw, saved]
            else:
                select = [] if decoder == "ffmpeg" else ["-c:v", decoder]
                command = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-f", container,
                           *select, "-i", saved, "-pix_fmt", "yuv420p", "-f", "yuv4mpegpipe", raw]
            subprocess.run(command, check=True, timeout=120, capture_output=True)
            if decoder == "libde265":
                require(raw.stat().st_size == group * I420_BYTES, "libde265 decoded the wrong frame count")
                observed[decoder] = digest(raw)
            else:
                observed[decoder] = y4m_digest(raw, group)
            require(observed[decoder] == expected, f"{decoder} decoded pixels differ from the model")
        os.link(saved, output)
    return observed


def verify(staged, capture, output, ffmpeg, dec265, hardware):
    host = json.loads((staged / "host-source.json").read_text())
    fixture_path = staged / "native-fixture.json"
    require(host["manifest_sha256"] == digest(fixture_path), "native fixture digest differs")
    fixture = json.loads(fixture_path.read_text())
    persona = fixture["persona_id"]
    variant = fixture.get("profile_variant")
    compact = persona == 4 or variant in COMPACT_WIDE_AV1_VARIANTS
    group = fixture["group"]
    seconds = fixture["duration_seconds"]
    full_clip = (group, seconds) == (FULL_CLIP_PICTURES, FULL_CLIP_COMMAND_SECONDS)
    expected_count = group if full_clip else FPS * seconds
    valid_group = ((persona, group, seconds) in ((1, 6, 3), (4, 12, 3), (4, 60, 600)) or
                   ((persona, group, seconds) == (1, 60, 600) and variant in SUSTAINED_WIDE_AV1_VARIANTS) or
                   (full_clip and ((persona == 1 and variant in (None, WIDE_AV1_Q116_FULL)) or
                                   (persona == 4 and variant is None))))
    require(valid_group and
            host["release_count"] == fixture["release_count"] == expected_count and expected_count % group == 0 and
            host["duration_seconds"] == seconds and len(fixture["frames"]) == group, "invalid route or frame grouping")
    all_keyframes = compact or variant in WIDE_AV1_VARIANTS
    frames = [{**frame, "keyframe": all_keyframes or index % 3 == 0}
              for index, frame in enumerate(fixture["frames"])]
    if full_clip or variant == WIDE_AV1_Q116_SUSTAINED:
        require(len({row["input_sha256"] for row in frames}) == group and fixture["source_time_base"] == "1/30000" and
                all((row["original_index"], row["source_pts"], row["source_dts"], row["duration"]) ==
                    (index, 1001 * index, 1001 * index, 1001) for index, row in enumerate(frames)),
                "camera capture requires distinct original pictures and timestamps")
    start, drained, observations, encoded, capture_sha = capture_rows(capture, host, frames, compact)
    identity = (physical_identity(host, capture, capture_sha, *hardware) if hardware else
                {"physical_hardware": False, "transport": "mock", "routed_timing_pass": False})
    header = {**identity, "scheduled_fps": FPS, "output_size": OUTPUT_SIZE, "persona_id": persona,
              "release_clock": "CLOCK_MONOTONIC", "start_ns": start, "drained_ns": drained,
              "outstanding_at_drain": 0}
    report = score([header, *observations], {"persona_id": persona, "frames": frames}, FPS, seconds, 50_000_000, 2,
                   release_count=expected_count if full_clip else None)
    reference = fixture["stock_decoder_i420_sha256"]
    require(reference.keys() == ({"ffmpeg", "libde265"} if persona == 4 else {"libdav1d", "libaom-av1"}),
            "two independent stock decoders are required")
    observed = stock_decodes(encoded, output, persona, group, reference, ffmpeg, dec265)
    scope = {FULL_CLIP_COMMAND_SECONDS: "single complete native camera replay",
             600: "ten-minute native camera qualification"}.get(seconds, "three-second native camera smoke")
    if full_clip:
        report["full_clip_exact"] = True
        report["full_clip_paced_hardware_pass"] = (identity["physical_hardware"] and report["cadence_pass"] and
                                                  report["deadline_misses"] == 0 and
                                                  report["peak_scheduled_backlog"] <= report["queue_capacity"])
        report["scheduled_source_release_span_ns"] = (group - 1) * NS_PER_SECOND // FPS
    report.update(identity, scope=scope, persona_id=persona,
                  capture_sha256=capture_sha, retained_group_sha256=sha256(encoded).hexdigest(),
                  native_fixture_sha256=digest(fixture_path), model_receipt_sha256=fixture["model_receipt_sha256"],
                  source_sha256=fixture["source_sha256"], source_time_base=fixture["source_time_base"],
                  independently_decoded_pictures=group, stock_decoder_i420_sha256=observed,
                  native_time_base=f"1/{FPS}", retained_group_picture_count=group,
                  replay_timestamp_map=[{key: row[key] for key in ("sequence", "pts", "dts", "fixture_index", "original_index",
                                                                  "source_pts", "source_dts", "duration", "output_bytes", "output_sha256")}
                                        for row in observations])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("native_profile", "capture", "encoded_group"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--ffmpeg", required=True, type=Path)
    parser.add_argument("--dec265", type=Path)
    hardware = ("image", "timing", "named_audit", "module", "campaign", "farm_log", "farm_exit")
    for name in hardware:
        parser.add_argument(f"--{name.replace('_', '-')}", type=Path)
    args = parser.parse_args()
    evidence = tuple(getattr(args, name) for name in hardware)
    if any(evidence) and not all(evidence):
        parser.error("physical verification requires the image, routed and named timing, module, campaign, farm log and farm exit")
    result = verify(args.native_profile, args.capture, args.encoded_group, args.ffmpeg, args.dec265,
                    evidence if all(evidence) else None)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
