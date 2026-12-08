#!/usr/bin/env python3
"""Build the 600-second compact native host for the verified q118 camera group."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from runpy import run_path
from shutil import copyfile
from struct import Struct
import sys
from tempfile import TemporaryDirectory

from camera_native_campaign import checked_host, digest, frame_paths, read, require, write
from camera_native_farm import WIDE_AV1_Q118_SUSTAINED, WIDE_AV1_VARIANTS
from native_dma.profiles.prepare import HERE as KERNEL_PROFILES, checked_bytes
from prepare_prores_camera_native import allocate_large_group, c_array, configure


HERE = Path(__file__).resolve().parent
STRIPE = HERE.parents[0] / "av1/mode/stripe_quality"
sys.path.insert(0, str(STRIPE))
from capture_p1_q118_oracle import camera_packets
import p1_q118_sixty as sixty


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


def prepare_host(six, host, record, firmware):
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
    module = configure(module, r"hawkeye/prores-lt-av1-q118-wide-6\.hwp", record["firmware"])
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


def prepare(profile, source, oracle, model, six, output):
    require(not output.exists() and not output.is_symlink(), "the sustained AV1 campaign already exists")
    verify = run_path(str(HERE.parents[1] / "tests/prores-lt-functional/audit_timing.py"))["verify_sources"]
    model_deck, fit_deck = profile / "model-project", profile / "fit-project"
    base = verify(model_deck, "p1")
    require(base in sixty.PARENTS and verify(fit_deck, "p1") == base, "the q118 board decks differ")
    identity = read(profile / "profile.json")
    pair = read(fit_deck / "preparation.json")["base_id_preimage"]
    require(identity["base_id"] == base and identity["source_identity"] == pair and pair["parent"] == sixty.PARENTS[base],
            "the staged profile does not bind the eligible q118 parent")
    pilot, _, _ = checked_host(six)
    require(pilot.get("profile_variant") == "progressive-wide-av1-q118" and pilot["base_id"] in (sixty.BASE, base),
            "the q118 module source must come from the verified six-picture campaign")
    for name, sha256sum in pair["linux_source_sha256"].items():
        require(Path(name).name == name and digest(six / name) == sha256sum and
                digest(profile / "linux-module" / name) == sha256sum,
                "the six-picture host source differs from the candidate's paired module input")
    inputs, timestamps = sixty.checked_inputs(source)
    oracle_receipt, model_receipt = oracle / "oracle.json", model / "result.json"
    reference, result = read(oracle_receipt), read(model_receipt)
    decoders = reference["stock_decoded_i420_sha256"]
    encoded_packets = reference["encoded_oracle_packets"]
    sizes = [row["bytes"] for row in encoded_packets]
    captured = (model / "capture.obu").read_bytes()
    capture_sha = sha256(captured).hexdigest()
    points = result["release_and_completion_times_ns"]
    require(len(points) == sixty.COUNT and result.get("release_hz", 32) == 32 and
            all(right[0] - left[0] == 31_250_000 and right[1] > left[1]
                for left, right in zip(points, points[1:])) and
            all(0 <= completion - release <= 50_000_000 for release, completion in points),
            "the paced replay must use the complete 32 Hz release grid and satisfy every deadline")
    require(result["base_id"] == base and reference["eligible_p1_base_id"] == sixty.BASE and result["route"] == "p1" and
            result["physical_hardware"] is False and reference["physical_hardware"] is False and
            result["frames"] == result["distinct_source_pictures"] == reference["frames"] == len(sizes) == sixty.COUNT and
            result["fps_first_to_last"] > 30 and result["misses_50ms"] == 0 and
            result["candidate_preparation_sha256"] == digest(model_deck / "preparation.json") and
            result["campaign_oracle_sha256"] == digest(oracle_receipt) and
            result["source_clip_sha256"] == reference["source_clip_sha256"] == sixty.SOURCE_CLIP_SHA and
            result["input_manifest_sha256"] == reference["input_manifest_sha256"] == sixty.INPUT_MANIFEST_SHA and
            result["expected_hd_nv12_sha256"] == reference["scaler_nv12_sha256"] == sixty.SCALER_CAPTURE_SHA and
            result["source_timestamps"] == reference["source_timestamps"] == timestamps and
            result["submitted_packet_sha256"] == [row["sha256"] for row in inputs] and
            result["capture_sha256"] == reference["camera_obu_sha256"] == capture_sha and
            result["stock_decoder_i420_sha256"] == decoders and len(set(decoders.values())) == 1 and
            set(decoders) == {"libaom-av1", "libdav1d"} and camera_packets(captured, sizes, count=sixty.COUNT) == encoded_packets,
            "the sixty-picture source, AV1 packets, stock decoders or paced replay differ")
    caps, firmware_leaf, _ = WIDE_AV1_VARIANTS[WIDE_AV1_Q118_SUSTAINED]
    require(result["c2h_read_only_caps"] == caps and result["h2c_request_bytes"] == 256 and
            result["packet_capacity_bytes"] == 131072 and all(0 < size <= 131072 for size in sizes),
            "unexpected q118 PCIe transfer bounds")

    with TemporaryDirectory(prefix="hawkeye-q118-sustained-", dir=output.parent) as temporary:
        campaign = Path(temporary) / "campaign"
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
        write(manifest, {"scope": "sixty original Blackmagic packets and exact q118 RTL AV1 output", "schema": 1,
                         "persona_id": 1, "input_size": [3840, 2160], "output_size": [1920, 1080],
                         "source_sha256": sixty.SOURCE_CLIP_SHA, "time_base": "1/30000",
                         "i420_sha256": decoders, "frames": staged_rows})
        record = {"scope": "sustained q118 AV1 camera profile pending routed and physical qualification",
                  "profile_variant": WIDE_AV1_Q118_SUSTAINED, "persona_id": 1, "group": sixty.COUNT,
                  "distinct_source_pictures": sixty.COUNT, "duration_seconds": 600, "release_fps": 32,
                  "release_count": 19200, "compact_capture_limit": 84 + 19200 * 92 + len(captured),
                  "base_id": base, "minimum_configured_read_request_bytes": 256, "c2h_capabilities": caps,
                  "keyframe_policy": "all-intra", "fixture_manifest_sha256": digest(manifest),
                  "model_receipt_sha256": digest(model_receipt), "source_sha256": sixty.SOURCE_CLIP_SHA,
                  "source_time_base": "1/30000", "capture_sha256": capture_sha,
                  "scaled_surface_model_sha256": sixty.SCALER_CAPTURE_SHA, "stock_decoder_i420_sha256": decoders,
                  "firmware": f"hawkeye/{firmware_leaf}",
                  "native_timestamps": "paced test descriptors use sequence as PTS and DTS", "frames": frames}
        prepare_host(six, host, record, firmware)
        campaign.rename(output)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("profile", "source", "oracle", "model", "six", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    prepare(args.profile, args.source, args.oracle, args.model, args.six, args.output)
