#!/usr/bin/env python3
"""Seal the progressive AV1 camera profile for the existing native farm campaign."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from runpy import run_path
from shutil import copyfile
from struct import Struct
from tempfile import TemporaryDirectory

from camera_native_campaign import checked_host, digest, frame_paths, read, require, write
from camera_native_farm import WIDE_AV1_VARIANTS


HERE = Path(__file__).resolve().parent
GROUP = 6
FORMAT = Struct("<8s6I6I")


def q118_smoke_prefix(result, capture, identity):
    stripe = HERE.parent / "av1/mode/stripe_quality"
    oracle = read(stripe / "p1-q118-profile-result.json")["oracle"]
    require(result["frames"] == result["distinct_source_pictures"] == 60 and result.get("release_hz", 32) == 32 and
            result["c2h_read_only_caps"] == "0x00800003" and result["misses_50ms"] == 0 and
            identity["codec_profile"]["qindex"] == 118 and identity["codec_profile"]["luma_frequency_window"] == 22,
            "a wide smoke derived from a longer replay requires the verified sixty-picture q118 profile")
    require(result["submitted_packet_sha256"][:GROUP] == oracle["submitted_prores_packet_sha256"] and
            len(set(result["stock_decoder_i420_sha256"].values())) == 1 and
            set(result["stock_decoder_i420_sha256"]) == {"libdav1d", "libaom-av1"} and
            digest(capture) == result["capture_sha256"], "the sixty-picture replay ancestry or capture differs")
    timing = result["release_and_completion_times_ns"]
    require(len(timing) == 60 and
            all(right[0] - left[0] == 31_250_000 and right[1] > left[1]
                for left, right in zip(timing, timing[1:])) and
            all(0 <= completion - release <= 50_000_000 for release, completion in timing),
            "the sixty-picture source does not have a complete 32 Hz timing trace")
    extent = sum(row["bytes"] for row in oracle["encoded_oracle_packets"])
    with capture.open("rb") as stream:
        prefix = sha256(stream.read(extent)).hexdigest()
    require(prefix == oracle["camera_obu_sha256"], "the captured six-picture prefix differs from the independent q118 oracle")
    pace = (GROUP - 1) * 1_000_000_000 / (timing[GROUP - 1][1] - timing[0][1])
    return {**result, "frames": GROUP, "distinct_source_pictures": GROUP, "fps_first_to_last": pace,
            "capture_sha256": prefix, "stock_decoder_i420_sha256": oracle["stock_decoded_i420_sha256"],
            "expected_hd_nv12_sha256": oracle["scaler_nv12_sha256"]}


def prepare(profile, source_fixture, model_receipt, output, model_capture=None):
    require(not output.exists() and not output.is_symlink(), "the wide camera preparation already exists")
    verify = run_path(str(HERE.parents[1] / "tests/prores-lt-functional/audit_timing.py"))["verify_sources"]
    base = verify(profile / "fit-project", "p1")
    model_deck = profile / "model-project"
    require(verify(model_deck, "p1") == base, "the wide fit and model decks differ")

    receipt = read(model_receipt)
    result = next((receipt[name] for name in ("progressive_board_model", "p1_board_model", "board_model") if name in receipt), receipt)
    linux = profile / "linux-module"
    staged_host = read(linux / "host-source.json")
    identity = staged_host["source_identity"]
    if model_capture is not None:
        result = q118_smoke_prefix(result, model_capture, identity)
    require(result["base_id"] == staged_host["base_id"] == base and result["route"] == "p1" and
            result["physical_hardware"] is False and result["frames"] == result["distinct_source_pictures"] == GROUP and
            result["fps_first_to_last"] > 30 and result["misses_50ms"] == 0 and
            result["candidate_preparation_sha256"] == digest(model_deck / "preparation.json"),
            "the sealed model did not qualify the six original pictures on this wide profile")
    variant = next((name for name, (caps, firmware, _) in WIDE_AV1_VARIANTS.items()
                    if caps == result["c2h_read_only_caps"] and firmware == identity["firmware"]["name"]), None)
    require(variant is not None, "unknown progressive AV1 image capabilities")
    capabilities, firmware_file, _ = WIDE_AV1_VARIANTS[variant]
    require(identity["c2h_caps"] == int(capabilities, 16) and
            identity["packet_capacity_bytes"] == result["packet_capacity_bytes"] == 131072 and
            result["h2c_request_bytes"] == read(model_deck / "preparation.json")["minimum_configured_read_request_bytes"] == 256,
            "the model and module must expose the same PCIe transfer bounds")

    firmware_name = f"hawkeye/{firmware_file}"
    require(staged_host["linux_profile"] == {"seconds": 3, "expected_c2h_caps": capabilities,
                                             "firmware_name": firmware_name, "keyframe_policy": "all-intra"},
            "unexpected wide kernel profile or keyframe policy")
    firmware = (linux / firmware_file).read_bytes()
    require(identity["firmware"] == {"name": firmware_file, "bytes": len(firmware),
                                     "sha256": sha256(firmware).hexdigest()}, "wide firmware hash differs")
    magic, *sizes = FORMAT.unpack_from(firmware)
    require(magic == b"HWPFX001" and len(firmware) == FORMAT.size + sum(sizes), "invalid wide firmware layout")

    original = read(source_fixture / "manifest.json")
    require(original["source_sha256"] == result["source_clip_sha256"] and original["input_size"] == [3840, 2160] and
            original["time_base"] == "1/30000" and len(original["frames"]) == GROUP, "original camera fixture differs")
    decoders = result["stock_decoder_i420_sha256"]
    require(set(decoders) == {"libdav1d", "libaom-av1"} and len(set(decoders.values())) == 1,
            "independent stock AV1 reconstruction differs")

    with TemporaryDirectory(prefix="hawkeye-wide-av1-", dir=output.parent) as temporary:
        stage = Path(temporary) / "campaign"
        fixture = stage / "fixture"
        host = stage / "host"
        fixture.mkdir(parents=True)
        host.mkdir()
        capture = sha256()
        cursor = FORMAT.size
        source_rows, frames = [], []
        for index, row in enumerate(original["frames"]):
            packet_bytes, output_bytes = sizes[index], sizes[index + GROUP]
            packet_end = cursor + packet_bytes
            output_end = packet_end + output_bytes
            packet, encoded = firmware[cursor:packet_end], firmware[packet_end:output_end]
            cursor = output_end
            packet_sha, output_sha = sha256(packet).hexdigest(), sha256(encoded).hexdigest()
            original_packet, _ = frame_paths(source_fixture, original["persona_id"], index)
            require(packet_sha == digest(original_packet) == row["input_sha256"] == result["submitted_packet_sha256"][index]
                    and packet_bytes == row["input_bytes"] and 0 < output_bytes <= 131072,
                    f"wide fixture differs from original picture {index}")
            capture.update(encoded)
            input_path, output_path = frame_paths(fixture, 1, index)
            input_path.write_bytes(packet)
            output_path.write_bytes(encoded)
            lengths = {"input_bytes": packet_bytes, "input_sha256": packet_sha,
                       "output_bytes": output_bytes, "output_sha256": output_sha}
            source_rows.append({**lengths, "pts": row["pts"], "dts": row["dts"],
                                "duration": row["duration"], "random_access": 1, "keyframe": 1})
            frames.append({**lengths, "fixture_index": index, "original_index": index,
                           "source_pts": row["pts"], "source_dts": row["dts"], "duration": row["duration"]})
        require(capture.hexdigest() == result["capture_sha256"], "wide firmware does not match the verified AV1 capture")
        manifest = fixture / "manifest.json"
        write(manifest, {"scope": "original Blackmagic packets and exact progressive AV1 RTL oracle", "schema": 1,
                         "persona_id": 1, "input_size": [3840, 2160], "output_size": [1920, 1080],
                         "source_sha256": original["source_sha256"], "time_base": original["time_base"],
                         "i420_sha256": decoders, "frames": source_rows})
        files = identity["linux_source_sha256"]
        for name, expected in files.items():
            require(Path(name).name == name and digest(linux / name) == expected, "wide Linux source identity differs")
            copyfile(linux / name, host / name)
        (host / firmware_file).write_bytes(firmware)
        native = host / "native-fixture.json"
        record = {"scope": "progressive wide AV1 camera smoke pending routed and physical qualification",
                  "profile_variant": variant, "persona_id": 1, "group": GROUP, "distinct_source_pictures": GROUP,
                  "duration_seconds": 3, "release_fps": 32, "release_count": 96, "base_id": base,
                  "minimum_configured_read_request_bytes": 256, "c2h_capabilities": capabilities,
                  "keyframe_policy": "all-intra",
                  "fixture_manifest_sha256": digest(manifest), "model_receipt_sha256": digest(model_receipt),
                  "source_sha256": original["source_sha256"], "source_time_base": original["time_base"],
                  "capture_sha256": capture.hexdigest(), "scaled_surface_model_sha256": result["expected_hd_nv12_sha256"],
                  "stock_decoder_i420_sha256": decoders, "firmware": firmware_name,
                  "native_timestamps": "paced test descriptors use sequence as PTS and DTS", "frames": frames}
        if model_capture is not None:
            record["source_model_frame_count"] = 60
            record["source_model_capture_sha256"] = digest(model_capture)
        write(native, record)
        files = {path.name: digest(path) for path in sorted(host.iterdir())}
        write(host / "host-source.json", {**record, "manifest_sha256": files[native.name], "sources": files})
        checked_host(host)
        stage.rename(output)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("profile", "source_fixture", "model_receipt", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--model-capture", type=Path, help="derive the six-picture smoke from a checked sixty-picture q118 capture")
    args = parser.parse_args()
    prepare(args.profile, args.source_fixture, args.model_receipt, args.output, args.model_capture)


if __name__ == "__main__":
    main()
