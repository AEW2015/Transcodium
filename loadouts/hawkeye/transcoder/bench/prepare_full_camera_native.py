#!/usr/bin/env python3
"""Seal one 135-picture native HawkEye replay of the unchanged Blackmagic clip."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import re
from runpy import run_path
from shutil import copyfile
from struct import Struct
from tempfile import TemporaryDirectory

from camera_native_campaign import checked_host, digest, frame_paths, read, require, write
from camera_native_farm import (FULL_CLIP_COMMAND_SECONDS, FULL_CLIP_PICTURES,
                                WIDE_AV1_Q116_FULL, WIDE_AV1_VARIANTS)
from prepare_prores_camera_native import INPUT_LIMIT, allocate_large_group, c_array, configure
from prepare_q118_sustained_campaign import compact_header
from verify_prores_camera_native import PCM_HEADER, PCM_ROW


HERE = Path(__file__).resolve().parent
TESTS = HERE.parents[1] / "tests/prores-lt-functional"
SCALER = TESTS / "blackmagic-all-135-scaler.json"
RESTRICTED_BASE = "b665d2247c546cd326ca5896abb8e6f8b5d22c6f84eedae39fbcf4430a4a4832"
RESTRICTED_BOARD = HERE.parents[3] / "benchmarks/hawkeye/physical-blackmagic-lt-av1-1080-diagnostic.json"
COUNT = FULL_CLIP_PICTURES
SECONDS = FULL_CLIP_COMMAND_SECONDS
FIRMWARE = Struct(f"<8s{COUNT * 2}I")


def packet_flags(persona, variant, index):
    return 1, int(persona == 4 or variant is not None or index % 3 == 0)


def materialize_concat(source, encoded, sizes_file, fixture, persona, variant, scaler, model, linked_inputs=None):
    index = read(source / "fixture.json")
    sizes = read(sizes_file)
    require(digest(source / "fixture.json") == scaler["original_fixture_sha256"] and
            index["clip_sha256"] == scaler["source_clip_sha256"] and
            index["demuxed_packet_sha256"] == scaler["source_camera_packet_sha256"] and
            len(sizes) == len(index["frames"]) == COUNT and
            all(type(size) is int and 0 < size <= 0x4C0000 for size in sizes),
            "concatenated input index or output packet lengths differ from the complete clip")
    fixture.mkdir(mode=0o700)
    rows = []
    with (source / "input.prores").open("rb") as packets, encoded.open("rb") as outputs:
        for sequence, (packet, size) in enumerate(zip(index["frames"], sizes, strict=True)):
            require(packet["frame"] == sequence and packet["offset"] == packets.tell() and
                    0 < packet["bytes"] <= INPUT_LIMIT, "invalid demuxed input offset or extent")
            raw, result = packets.read(packet["bytes"]), outputs.read(size)
            require(len(raw) == packet["bytes"] and len(result) == size and
                    sha256(raw).hexdigest() == packet["packet_sha256"], "concatenated camera packet differs")
            input_path, output_path = frame_paths(fixture, persona, sequence)
            if linked_inputs is None:
                input_path.write_bytes(raw)
            else:
                linked, _ = frame_paths(linked_inputs, persona, sequence)
                linked = linked.resolve(strict=True)
                require(linked.is_file() and linked.stat().st_size == packet["bytes"] and
                        digest(linked) == packet["packet_sha256"], f"linked original camera packet differs at picture {sequence}")
                input_path.symlink_to(linked)
            output_path.write_bytes(result)
            pts, dts, duration = scaler["source_timestamps"][sequence]
            random_access, keyframe = packet_flags(persona, variant, sequence)
            rows.append({"pts": pts, "dts": dts, "duration": duration, "random_access": random_access,
                         "keyframe": keyframe, "input_bytes": packet["bytes"], "input_sha256": packet["packet_sha256"],
                         "output_bytes": size, "output_sha256": sha256(result).hexdigest()})
        require(not packets.read(1) and not outputs.read(1), "concatenated fixtures contain excess packets")
    write(fixture / "manifest.json",
          {"scope": "complete original Blackmagic compressed input and independently checked oracle",
           "schema": 1, "persona_id": persona, "source_sha256": scaler["source_clip_sha256"],
           "time_base": scaler["source_time_base"], "input_size": scaler["input_dimensions"],
           "output_size": scaler["output_dimensions"], "scaled_surface_sha256": scaler["rtl_1080p_nv12_sha256"],
           "i420_sha256": model["stock_decoder_i420_sha256"], "frames": rows})


def verify_model(deck, model_path, pilot, scaler, *, restricted):
    model = read(model_path)
    persona, base = pilot["persona_id"], pilot["base_id"]
    route = f"p{persona}"
    verify_sources = run_path(str(TESTS / "audit_timing.py"))["verify_sources"]
    require(verify_sources(deck, route) == base == model["base_id"] and model["route"] == route and
            model["physical_hardware"] is False and model["frames"] == model["distinct_source_pictures"] == COUNT and
            model["source_clip_sha256"] == pilot["source_sha256"] == scaler["source_clip_sha256"] and
            model.get("expected_hd_nv12_sha256", model.get("scaled_surface_sha256")) ==
            scaler["rtl_1080p_nv12_sha256"] and model["source_timestamps"] == scaler["source_timestamps"],
            "the staged camera fixture, native sources, scaler or ordered packets differ")
    decoders = model["stock_decoder_i420_sha256"]
    require(decoders.keys() == ({"libaom-av1", "libdav1d"} if persona == 1 else {"ffmpeg", "libde265"}),
            "the model must record both independent stock decoders")
    require(len(set(decoders.values())) == 1, "the two model decoders disagree")
    if restricted:
        physical = read(RESTRICTED_BOARD)
        require(base == RESTRICTED_BASE == physical["base_id"] and persona == 1 and
                pilot.get("profile_variant") is None and
                pilot["manifest_sha256"] == physical["native_fixture_sha256"] and
                pilot["capture_sha256"] == physical["retained_group_sha256"] and
                pilot["model_receipt_sha256"] == physical["model_receipt_sha256"] and
                physical["physical_hardware"] is physical["routed_timing_pass"] is physical["restored"] is True,
                "separate decoder/scaler and encoder oracles require the exact restored b665 pilot")
    else:
        points = model["release_and_completion_times_ns"]
        require(model["candidate_preparation_sha256"] == digest(deck / "preparation.json") and
                model["release_hz"] == 32 and model["fps_first_to_last"] > 30 and model["misses_50ms"] == 0 and
                len(points) == COUNT and
                all(right[0] - left[0] == 31_250_000 and right[1] > left[1]
                    for left, right in zip(points, points[1:])) and
                all(0 <= complete - release <= 50_000_000 for release, complete in points),
                "the joined model must verify every release and completion on the native board-top schedule")
    return model


def write_firmware(stream, fixture, manifest, pilot, model, scaler, output_limit):
    persona, variant = pilot["persona_id"], pilot.get("profile_variant")
    rows = manifest["frames"]
    require(manifest.get("schema", 1) == 1 and len(rows) == COUNT and manifest["persona_id"] == persona and
            manifest["source_sha256"] == scaler["source_clip_sha256"] and
            manifest["scaled_surface_sha256"] == scaler["rtl_1080p_nv12_sha256"] and
            manifest["time_base"] == scaler["source_time_base"] and
            (manifest["input_size"], manifest["output_size"]) ==
            (scaler["input_dimensions"], scaler["output_dimensions"]) and
            manifest["i420_sha256"] == model["stock_decoder_i420_sha256"] and
            [row["input_sha256"] for row in rows] ==
            model.get("submitted_packet_sha256", model.get("submitted_prores_packet_sha256")),
            "the full fixture geometry, scaler, source or independent decodes differ")
    stream.write(FIRMWARE.pack(b"HWPFX001", *(row[key] for key in ("input_bytes", "output_bytes") for row in rows)))
    capture, inputs, frames = sha256(), sha256(), []
    for sequence, row in enumerate(rows):
        require((row["random_access"], row["keyframe"]) == packet_flags(persona, variant, sequence) and
                [row["pts"], row["dts"], row["duration"]] == scaler["source_timestamps"][sequence],
                f"original timestamp, packet or codec flags differ at picture {sequence}")
        fields = {key: row[key] for key in ("input_bytes", "input_sha256", "output_bytes", "output_sha256")}
        if sequence < 6:
            require(all(pilot["frames"][sequence][key] == value for key, value in fields.items()),
                    f"the full oracle differs from the same-base pilot at picture {sequence}")
        for path, kind, limit in zip(frame_paths(fixture, persona, sequence), ("input", "output"),
                                     (INPUT_LIMIT, output_limit), strict=True):
            require(0 < path.stat().st_size == row[f"{kind}_bytes"] <= limit,
                    f"input or output extent differs at picture {sequence}")
            data = path.read_bytes()
            require(sha256(data).hexdigest() == row[f"{kind}_sha256"], f"{kind} digest differs at picture {sequence}")
            (capture if kind == "output" else inputs).update(data)
            stream.write(data)
        frames.append({**fields, "fixture_index": sequence, "original_index": sequence,
                       "source_pts": row["pts"], "source_dts": row["dts"], "duration": row["duration"]})
    require(inputs.hexdigest() == scaler["source_camera_packet_sha256"] and
            capture.hexdigest() == model["capture_sha256"], "the staged input or output differs from the pinned clip and oracle")
    return frames


def expand_sources(pilot_path, pilot, host, record, firmware):
    for name in ("Makefile", "hawkeye_paced_two_slot.c", "hawkeye_payload_abi.h"):
        copyfile(pilot_path / name, host / name)
    name = "hawkeye_native_diag.c"
    module = (pilot_path / name).read_text()
    module = configure(module, r"(?m)^#define PACED_GROUP \d+U$", f"#define PACED_GROUP {COUNT}U")
    if "sizeof(struct paced_firmware) == 56" in module:
        module = configure(module, r"sizeof\(struct paced_firmware\) == 56",
                           "sizeof(struct paced_firmware) == 8 + PACED_GROUP * 2 * sizeof(__le32)")
    module = configure(module, r"(?m)^#define PACED_FIRMWARE_BYTES \d+U$",
                       f"#define PACED_FIRMWARE_BYTES {firmware.stat().st_size}U")
    module = configure(module, r"expected_sha256\[SHA256_DIGEST_SIZE\] = \{[^}]+\};",
                       f"expected_sha256[SHA256_DIGEST_SIZE] = {c_array(digest(firmware))};")
    module = configure(module, re.escape(pilot["firmware"]), record["firmware"])
    module = configure(module, r"paced_seconds != 3\)", f"paced_seconds != {SECONDS})")
    (host / name).write_text(module)
    name = "hawkeye_paced_two_slot.h"
    scheduler = configure((pilot_path / name).read_text(), r"(?m)^#define HK_GROUP \d+U$", f"#define HK_GROUP {COUNT}U")
    scheduler = configure(scheduler, r"(?m)^#define HK_MAX_PICTURES .+$", "#define HK_MAX_PICTURES HK_GROUP")
    (host / name).write_text(scheduler)
    native = host / "native-fixture.json"
    write(native, record)
    manifest_sha = digest(native)
    name = "hawkeye_paced_two_slot_linux.h"
    header = (pilot_path / name).read_text()
    if record.get("profile_variant") == WIDE_AV1_Q116_FULL:
        header = compact_header(header, manifest_sha, record["frames"], record["compact_capture_limit"])
    else:
        if pilot["persona_id"] == 4:
            header = configure(header, r"pcm_manifest_sha256\[32\] = \{[^}]+\};",
                               f"pcm_manifest_sha256[32] = {c_array(manifest_sha)};")
            hashes = ",\n\t".join(c_array(row["output_sha256"]) for row in record["frames"])
            header = configure(header, r"pcm_oracle_sha256\[HK_GROUP\]\[32\] = \{[\s\S]+?\n\};",
                               f"pcm_oracle_sha256[HK_GROUP][32] = {{\n\t{hashes},\n}};")
            header = configure(header, r"if \(extent > \d+U\)", f"if (extent > {record['compact_capture_limit']}U)")
        header = allocate_large_group(header)
    header = configure(header, r"config->picture_count = HK_FPS \* paced_seconds;",
                       "config->picture_count = HK_GROUP;")
    (host / name).write_text(header)
    sources = {path.name: digest(path) for path in sorted(host.iterdir())}
    write(host / "host-source.json", {**record, "manifest_sha256": manifest_sha, "sources": sources})
    checked_host(host)


def prepare(fixture, deck, model_path, pilot_path, output, *, restricted=False, encoded=None, sizes=None, linked_inputs=None):
    require(not output.exists() and not output.is_symlink(), "the full-camera preparation already exists")
    require((encoded is None) == (sizes is None), "a concatenated oracle needs both its data and packet lengths")
    require(linked_inputs is None or encoded is not None, "linked original inputs require a concatenated fixture")
    pilot, _, _ = checked_host(pilot_path)
    persona, variant = pilot["persona_id"], pilot.get("profile_variant")
    require(pilot["duration_seconds"] == 3 and ((restricted and persona == 1 and variant is None) or
            (not restricted and ((persona == 1 and variant == "progressive-wide-av1-q116") or persona == 4))),
            "expected the exact same-base three-second pilot for the selected full-camera path")
    scaler = read(SCALER)
    model = verify_model(deck, model_path, pilot, scaler, restricted=restricted)
    compact = persona == 4 or variant is not None
    output_limit = 0x4C0000 if persona == 4 else 131072 if compact else 65536
    firmware_leaf = WIDE_AV1_VARIANTS[WIDE_AV1_Q116_FULL][1] if variant else f"blackmagic-prores-lt-p{persona}-{COUNT}.hwp"
    with TemporaryDirectory(prefix="hawkeye-full-camera-", dir=output.parent) as temporary:
        staged = Path(temporary) / "campaign"
        host = staged / "host"
        host.mkdir(parents=True)
        if encoded is not None:
            materialized = staged / "fixture"
            materialize_concat(fixture, encoded, sizes, materialized, persona, variant, scaler, model, linked_inputs)
            fixture = materialized
        manifest_path = fixture / "manifest.json"
        if restricted:
            require(digest(manifest_path) == model["manifest_sha256"], "the separate encoder oracle manifest differs")
        firmware = host / firmware_leaf
        with firmware.open("xb") as stream:
            frames = write_firmware(stream, fixture, read(manifest_path), pilot, model, scaler, output_limit)
        record = {"scope": "complete original Blackmagic camera replay pending physical verification",
                  "persona_id": persona, "group": COUNT, "distinct_source_pictures": COUNT,
                  "duration_seconds": SECONDS, "release_fps": 32, "release_count": COUNT,
                  "base_id": pilot["base_id"],
                  "minimum_configured_read_request_bytes": pilot["minimum_configured_read_request_bytes"],
                  "fixture_manifest_sha256": digest(manifest_path), "model_receipt_sha256": digest(model_path),
                  "scaler_receipt_sha256": digest(SCALER),
                  "source_sha256": scaler["source_clip_sha256"], "source_time_base": scaler["source_time_base"],
                  "capture_sha256": model["capture_sha256"], "scaled_surface_model_sha256": scaler["rtl_1080p_nv12_sha256"],
                  "stock_decoder_i420_sha256": model["stock_decoder_i420_sha256"], "firmware": f"hawkeye/{firmware_leaf}",
                  "native_timestamps": "paced descriptors use sequence IDs, with original PTS and DTS retained in the map",
                  "frames": frames}
        if restricted:
            record.update(model_kind="separate decoder/scaler and encoder oracles",
                          pilot_physical_receipt_sha256=digest(RESTRICTED_BOARD))
        else:
            record["model_kind"] = "joined board-top replay"
        if compact:
            record["compact_capture_limit"] = PCM_HEADER.size + COUNT * PCM_ROW.size + sum(
                row["output_bytes"] for row in frames)
        if variant is not None:
            record.update(profile_variant=WIDE_AV1_Q116_FULL, c2h_capabilities=pilot["c2h_capabilities"],
                          keyframe_policy=pilot["keyframe_policy"])
        expand_sources(pilot_path, pilot, host, record, firmware)
        staged.rename(output)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("fixture", "model_project", "model_receipt", "pilot_host", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--restricted-oracle", action="store_true")
    parser.add_argument("--encoded", type=Path, help="materialize split fixtures using this concatenated oracle")
    parser.add_argument("--encoded-sizes", type=Path, help="packet lengths for the concatenated oracle")
    parser.add_argument("--linked-inputs", type=Path, help="reuse independently checked original split packet files")
    args = parser.parse_args()
    prepare(args.fixture, args.model_project, args.model_receipt, args.pilot_host, args.output,
            restricted=args.restricted_oracle, encoded=args.encoded, sizes=args.encoded_sizes, linked_inputs=args.linked_inputs)
