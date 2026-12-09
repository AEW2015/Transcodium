#!/usr/bin/env python3
"""Build the 600-second compact native host for a verified q118 or q116 camera group."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from re import MULTILINE, escape, findall
from runpy import run_path
from shutil import copyfile
from struct import Struct
import sys
from tempfile import TemporaryDirectory

from camera_native_campaign import checked_host, digest, frame_paths, read, require, write
from camera_native_farm import WIDE_AV1_Q116_SUSTAINED, WIDE_AV1_Q118_SUSTAINED, WIDE_AV1_VARIANTS
from native_dma.profiles.prepare import HERE as KERNEL_PROFILES, checked_bytes
from prepare_prores_camera_native import allocate_large_group, c_array, configure


HERE = Path(__file__).resolve().parent
STRIPE = HERE.parents[0] / "av1/mode/stripe_quality"
sys.path.insert(0, str(STRIPE))
from capture_p1_q118_oracle import camera_packets
import p1_q118_sixty as sixty
from score_captured_stripe import FRAME_BYTES, decoded_digest
from stage_q116_level41_high import CANDIDATE_PREFIX, CONTROL_PREFIX, checked_sequence_header, replace_sequence_prefix


def compact_header(original, manifest_sha, frames, limit):
    source = read(KERNEL_PROFILES / "profiles.json")["prores-hevc-mixed-module"]["sources"]
    donor = source["hawkeye_paced_two_slot_linux.h"]
    template = checked_bytes(KERNEL_PROFILES / donor["path"], donor["sha256"]).decode()
    journal = template[template.index("struct pcm_journal_header {"):template.index("static int duplex_profile_ready(")]
    profile = original[original.index("static int duplex_profile_ready("):original.index("static int run_paced_duplex(")]
    prefix = original[:original.index("static int duplex_record(")]
    prefix = configure(prefix, r"u8 \*cursor, \*end;", "u8 *cursor, *end, *first_group, *capture_end;")
    run = template[template.index("static int run_paced_duplex("):]
    run = configure(run, r"group\.max_output \+ 32", "group.max_output")
    run = configure(run, r"header->persona = cpu_to_le32\(4\);", "header->persona = cpu_to_le32(1);")
    run = configure(run, r"if \(extent > \d+U\)", f"if (extent > {limit}U)")
    journal = configure(journal, r"pcm_manifest_sha256\[32\] = \{[^}]+\};",
                        f"pcm_manifest_sha256[32] = {c_array(manifest_sha)};")
    hashes = ",\n\t".join(c_array(row["output_sha256"]) for row in frames)
    journal = configure(journal, r"pcm_oracle_sha256\[HK_GROUP\]\[32\] = \{[\s\S]+?\n\};",
                        f"pcm_oracle_sha256[HK_GROUP][32] = {{\n\t{hashes},\n}};")
    return allocate_large_group(prefix + journal + profile + run)


def prepare_host(six, host, record, firmware, pilot_firmware):
    for name in ("Makefile", "hawkeye_paced_two_slot.c", "hawkeye_payload_abi.h"):
        copyfile(six / name, host / name)
    name = "hawkeye_native_diag.c"
    module = (six / name).read_text()
    module = configure(module, r"(?m)^#define PACED_GROUP 6U$", "#define PACED_GROUP 60U")
    module = configure(module, r"sizeof\(struct paced_firmware\) == 56",
                       "sizeof(struct paced_firmware) == 8 + PACED_GROUP * 2 * sizeof(__le32)")
    module = configure(module, r"(?m)^#define PACED_FIRMWARE_BYTES \d+U$",
                       f"#define PACED_FIRMWARE_BYTES {firmware.stat().st_size}U")
    module = configure(module, r"expected_sha256\[SHA256_DIGEST_SIZE\] = \{[^}]+\};",
                       f"expected_sha256[SHA256_DIGEST_SIZE] = {c_array(digest(firmware))};")
    module = configure(module, escape(pilot_firmware), record["firmware"])
    module = configure(module, r"paced_seconds != 3\)", "paced_seconds != 600)")
    (host / name).write_text(module)
    name = "hawkeye_paced_two_slot.h"
    scheduler = configure((six / name).read_text(), r"(?m)^#define HK_GROUP 6U$", "#define HK_GROUP 60U")
    (host / name).write_text(scheduler)
    native = host / "native-fixture.json"
    write(native, record)
    name = "hawkeye_paced_two_slot_linux.h"
    header = compact_header((six / name).read_text(), digest(native), record["frames"], record["compact_capture_limit"])
    (host / name).write_text(header)
    files = {path.name: digest(path) for path in sorted(host.iterdir())}
    write(host / "host-source.json", {**record, "manifest_sha256": files[native.name], "sources": files})
    checked_host(host)


def level41_prefix(capture, sizes, reference):
    with capture.open("rb") as stream:
        candidate = stream.read(sum(sizes))
    control = replace_sequence_prefix(candidate, sizes, CANDIDATE_PREFIX, CONTROL_PREFIX)
    require(sha256(control).hexdigest() == reference["camera_obu_sha256"] and
            camera_packets(control, sizes, count=sixty.COUNT) == reference["encoded_oracle_packets"],
            "the actual opening sixty AV1 packets differ outside the proved Level 4.1 High prefix")
    return {**reference, "camera_obu_sha256": sha256(candidate).hexdigest(),
            "encoded_oracle_packets": camera_packets(candidate, sizes, count=sixty.COUNT)}


def exact_prefix_run(model, result, points, count):
    trace_path = model / "replay.log"
    trace = trace_path.read_text()
    origin, = findall(r"^PRORES_DUPLEX_RELEASE_START ns=(\d+)$", trace, flags=MULTILINE)
    rows = [tuple(map(int, match)) for match in findall(
        r"^PRORES_DUPLEX_NATIVE_EXACT sequence=(\d+) bytes=(\d+) ns=(\d+)$", trace, flags=MULTILINE)]
    require(trace.count(f"HAWKEYE_PRORES_NATIVE_DUPLEX_EXACT frames={count} ") == 1 and
            [row[0] for row in rows] == list(range(count)) and
            [[int(origin) + index * 31_250_000, completion] for index, _, completion in rows] == points,
            "the completed replay transcript differs from the ordered model timing receipt")
    require(digest(model / "board_tb.sv") == result["model_testbench_sha256"],
            "the completed replay's original timestamp checks differ from the model source")
    opening = points[:sixty.COUNT]
    return {"source_model_replay_trace_sha256": digest(trace_path),
            "source_model_preparation_sha256": result["candidate_preparation_sha256"],
            "prefix_release_and_completion_times_ns": opening,
            "prefix_fps_first_to_last": (sixty.COUNT - 1) * 1_000_000_000 / (opening[-1][1] - opening[0][1]),
            "prefix_worst_release_to_host_ns": max(completion - release for release, completion in opening)}


def prepare(profile, source, oracle, model, six, output, *, qindex=118, full_clip_source=None, ffmpeg="ffmpeg"):
    require(not output.exists() and not output.is_symlink(), "the sustained AV1 campaign already exists")
    require(qindex in (116, 118) and (full_clip_source is None or qindex == 116),
            "the whole-clip source is only available with the pinned q116 profile")
    variant = WIDE_AV1_Q116_SUSTAINED if qindex == 116 else WIDE_AV1_Q118_SUSTAINED
    verify = run_path(str(HERE.parents[1] / "tests/prores-lt-functional/audit_timing.py"))["verify_sources"]
    model_deck, fit_deck = profile / "model-project", profile / "fit-project"
    base = verify(model_deck, "p1")
    require(verify(fit_deck, "p1") == base, "the paired AV1 board decks differ")
    identity = read(profile / "profile.json")
    pair = read(fit_deck / "preparation.json")["base_id_preimage"]
    require(identity["base_id"] == base and identity["source_identity"] == pair and
            read(model_deck / "preparation.json")["base_id_preimage"] == pair and
            pair["codec_profile"]["qindex"] == qindex, "the staged profile does not bind the requested AV1 deck")
    oracle_receipt, model_receipt = oracle / "oracle.json", model / "result.json"
    reference, result = read(oracle_receipt), read(model_receipt)
    level41 = qindex == 116 and checked_sequence_header(pair)
    if qindex == 116:
        from replay_p1_wide_av1 import checked_full_clip, q116_sixty_fixture

        inputs, timestamps = q116_sixty_fixture(identity, source, oracle_receipt)
        oracle_base = reference["eligible_p1_base_id"]
        require(result["codec_profile"] == pair["codec_profile"], "the q116 replay must use the exact paired codec profile")
    else:
        require(base in sixty.PARENTS and pair["parent"] == sixty.PARENTS[base] and
                reference["input_manifest_sha256"] == sixty.INPUT_MANIFEST_SHA,
                "the staged profile or input manifest does not bind the eligible q118 parent")
        inputs, timestamps = sixty.checked_inputs(source)
        oracle_base = sixty.BASE
    pilot, _, _ = checked_host(six)
    require(pilot.get("profile_variant") == f"progressive-wide-av1-q{qindex}" and
            pilot["base_id"] in (oracle_base, base), "the module source must come from the verified six-picture campaign")
    for name, sha256sum in pair["linux_source_sha256"].items():
        require(Path(name).name == name and digest(six / name) == sha256sum and
                digest(profile / "linux-module" / name) == sha256sum,
                "the six-picture host source differs from the candidate's paired module input")
    if qindex == 116:
        firmware_name = pair["firmware"]["name"]
        require(pilot["firmware"] == f"hawkeye/{firmware_name}" and
                pilot["sources"][firmware_name] == pair["firmware"]["sha256"] and
                digest(profile / "linux-module" / firmware_name) == pair["firmware"]["sha256"],
                "the six-picture host firmware differs from the paired q116 input")
    decoders = reference["stock_decoded_i420_sha256"]
    sizes = [row["bytes"] for row in reference["encoded_oracle_packets"]]
    require(len(sizes) == sixty.COUNT and all(type(size) is int and 0 < size <= 131072 for size in sizes),
            "the sustained group must contain sixty complete AV1 packets within the native extent")
    points = result["release_and_completion_times_ns"]
    capture = model / "capture.obu"
    if level41:
        reference = level41_prefix(capture, sizes, reference)
    encoded_packets = reference["encoded_oracle_packets"]
    if full_clip_source is not None:
        _, full_frames, full_timestamps, proof = checked_full_clip(identity, full_clip_source, capture, received_level41=level41)
        count = len(full_frames)
        require(all(result.get(key) == value for key, value in proof.items()) and
                full_frames[:sixty.COUNT] == encoded_packets and full_timestamps[:sixty.COUNT] == timestamps,
                "the full q116 replay differs from the exact original clip and opening sustained group")
    else:
        count = sixty.COUNT
        require(result["campaign_oracle_sha256"] == digest(oracle_receipt) and
                result["input_manifest_sha256"] == sixty.INPUT_MANIFEST_SHA and
                result["expected_hd_nv12_sha256"] == reference["scaler_nv12_sha256"] == sixty.SCALER_CAPTURE_SHA and
                result["source_timestamps"] == reference["source_timestamps"] == timestamps and
                result["submitted_packet_sha256"] == [row["sha256"] for row in inputs] and
                result["capture_sha256"] == reference["camera_obu_sha256"] and
                result["stock_decoder_i420_sha256"] == decoders and capture.stat().st_size == sum(sizes),
                "the sixty-picture camera inputs, reconstruction or paced replay differ")
    with capture.open("rb") as stream:
        captured = stream.read(sum(sizes))
    capture_sha = sha256(captured).hexdigest()
    require(len(points) == count and result.get("release_hz", 32) == 32 and
            all(right[0] - left[0] == 31_250_000 and right[1] > left[1]
                for left, right in zip(points, points[1:])) and
            all(0 <= completion - release <= 50_000_000 for release, completion in points) and
            (points[-1][1] - points[0][1]) * 30 < (count - 1) * 1_000_000_000,
            "the paced replay must use the complete 32 Hz release grid and satisfy every deadline")
    require(result["base_id"] == base and reference["eligible_p1_base_id"] == oracle_base and result["route"] == "p1" and
            result["physical_hardware"] is False and reference["physical_hardware"] is False and
            result["frames"] == result["distinct_source_pictures"] == count and
            reference["frames"] == sixty.COUNT and
            result["fps_first_to_last"] > 30 and result["misses_50ms"] == 0 and
            result["candidate_preparation_sha256"] == digest(model_deck / "preparation.json") and
            result["source_clip_sha256"] == reference["source_clip_sha256"] == sixty.SOURCE_CLIP_SHA and
            reference["camera_obu_sha256"] == capture_sha and len(set(decoders.values())) == 1 and
            set(decoders) == {"libaom-av1", "libdav1d"} and camera_packets(captured, sizes, count=sixty.COUNT) == encoded_packets,
            "the sixty-picture source, AV1 packets, stock decoders or paced replay differ")
    caps, firmware_leaf, _ = WIDE_AV1_VARIANTS[variant]
    require(result["c2h_read_only_caps"] == caps and result["h2c_request_bytes"] == 256 and
            result["packet_capacity_bytes"] == 131072,
            "unexpected sustained AV1 PCIe transfer bounds")
    projection = exact_prefix_run(model, result, points, count) if level41 else {}

    with TemporaryDirectory(prefix=f"hawkeye-q{qindex}-sustained-", dir=output.parent) as temporary:
        campaign = Path(temporary) / "campaign"
        if level41:
            captured_prefix = Path(temporary) / "captured-prefix.obu"
            captured_prefix.write_bytes(captured)
            require({codec: decoded_digest(ffmpeg, codec, captured_prefix, FRAME_BYTES * sixty.COUNT)
                     for codec in decoders} == decoders, "the captured Level 4.1 High opening sixty differ in stock decoders")
        fixture, host = campaign / "fixture", campaign / "host"
        fixture.mkdir(parents=True)
        host.mkdir()
        firmware = host / firmware_leaf
        frames, staged_rows = [], []
        offset = 0
        layout = Struct(f"<8s{sixty.COUNT * 2}I")
        with firmware.open("xb") as stream:
            stream.write(layout.pack(b"HWPFX001", *(row["bytes"] for row in inputs), *sizes))
            for index, (packet, encoded, timestamp) in enumerate(zip(inputs, encoded_packets, timestamps, strict=True)):
                pts, dts, duration = timestamp
                packet_path, output_path = frame_paths(fixture, 1, index)
                copyfile(source / f"frame-{index}.prores", packet_path)
                output_path.write_bytes(captured[offset:offset + encoded["bytes"]])
                offset += encoded["bytes"]
                stream.write(packet_path.read_bytes())
                stream.write(output_path.read_bytes())
                sizes_and_hashes = {"input_bytes": packet["bytes"], "input_sha256": packet["sha256"],
                                    "output_bytes": encoded["bytes"], "output_sha256": encoded["sha256"]}
                staged_rows.append({**sizes_and_hashes, "pts": pts, "dts": dts, "duration": duration,
                                    "random_access": 1, "keyframe": 1})
                frames.append({**sizes_and_hashes, "fixture_index": index, "original_index": index,
                               "source_pts": pts, "source_dts": dts, "duration": duration})
        manifest = fixture / "manifest.json"
        write(manifest, {"scope": f"sixty original Blackmagic packets and exact q{qindex} RTL AV1 output", "schema": 1,
                         "persona_id": 1, "input_size": [3840, 2160], "output_size": [1920, 1080],
                         "source_sha256": sixty.SOURCE_CLIP_SHA, "time_base": "1/30000",
                         "i420_sha256": decoders, "frames": staged_rows})
        record = {"scope": f"sustained q{qindex} AV1 camera profile pending routed and physical qualification",
                  "profile_variant": variant, "persona_id": 1, "group": sixty.COUNT,
                  "distinct_source_pictures": sixty.COUNT, "duration_seconds": 600, "release_fps": 32,
                  "release_count": 19200, "compact_capture_limit": 84 + 19200 * 92 + len(captured),
                  "base_id": base, "minimum_configured_read_request_bytes": 256, "c2h_capabilities": caps,
                  "keyframe_policy": "all-intra", "fixture_manifest_sha256": digest(manifest),
                  "model_receipt_sha256": digest(model_receipt), "source_sha256": sixty.SOURCE_CLIP_SHA,
                  "source_time_base": "1/30000", "capture_sha256": capture_sha,
                  "scaled_surface_model_sha256": sixty.SCALER_CAPTURE_SHA, "stock_decoder_i420_sha256": decoders,
                  "firmware": f"hawkeye/{firmware_leaf}",
                  "native_timestamps": "paced test descriptors use sequence as PTS and DTS", "frames": frames}
        if full_clip_source is not None:
            record.update(source_model_frame_count=count, source_model_capture_sha256=result["capture_sha256"],
                          campaign_oracle_sha256=digest(oracle_receipt))
        if level41:
            record.update(av1_sequence_header=pair["av1_sequence_header"], **projection)
        prepare_host(six, host, record, firmware, pilot["firmware"])
        campaign.rename(output)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("profile", "source", "oracle", "model", "six", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--qindex", choices=(116, 118), type=int, default=118)
    parser.add_argument("--full-clip-source", type=lambda value: Path(value).resolve(),
                        help="exact original 135-picture input fixture for a completed full q116 model")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg for both stock decoder checks on the Level 4.1 High prefix")
    args = parser.parse_args()
    prepare(args.profile, args.source, args.oracle, args.model, args.six, args.output, qindex=args.qindex,
            full_clip_source=args.full_clip_source, ffmpeg=args.ffmpeg)
