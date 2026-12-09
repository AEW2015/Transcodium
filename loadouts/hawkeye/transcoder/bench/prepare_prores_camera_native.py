#!/usr/bin/env python3
"""Stage a bounded native PCIe replay host and camera firmware from verified records."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from struct import pack
from tempfile import TemporaryDirectory

from farm_bar0_smoke import frame_paths
from native_dma.profiles.prepare import HERE as PROFILES, prepare
from prepare_prores_camera_input import digest


ROUTES = {1: ("p1", "prores-hd-module", 6, 65536), 4: ("p4", "prores-hevc-mixed-module", 12, 0x4C0000)}
FPS = 32
SECONDS = 3
INPUT_LIMIT = 0x3FFF80


def require(condition, message):
    if not condition:
        raise ValueError(message)


def configure(source, pattern, replacement):
    result, count = re.subn(pattern, lambda _: replacement, source)
    require(count == 1, f"native profile source anchor differs: {pattern}")
    return result


def c_array(checksum):
    return "{ " + ", ".join(f"0x{byte:02x}" for byte in bytes.fromhex(checksum)) + " }"


def allocate_large_group(source):
    """Keep the sixty-frame fixture arrays off the farm kernel stack."""
    prefix, separator, run = source.partition("static int run_paced_duplex(")
    require(bool(separator), "paced runner is missing")
    run = configure(run, r"struct paced_group group = \{\};\n\tstruct hk_config config = \{[\s\S]*?\n\t\};",
                    "struct paced_group *group;\n\tstruct hk_config *config;")
    run = configure(run, r"\tinput_limit = HK_MAX_INPUT;",
                    "\tgroup = kzalloc(sizeof(*group), GFP_KERNEL);\n"
                    "\tconfig = kzalloc(sizeof(*config), GFP_KERNEL);\n"
                    "\tif (!group || !config) {\n\t\tret = -ENOMEM;\n\t\tgoto free_config;\n\t}\n"
                    "\tconfig->picture_count = HK_FPS * paced_seconds;\n"
                    "\tconfig->phase_timeout_ns = 2ULL * NSEC_PER_SEC;\n\tinput_limit = HK_MAX_INPUT;")
    run = configure(run, r"(ret = request_firmware_direct\(&firmware, paced_name, &diag->pdev->dev\);\n\tif \(ret\)\n)\t\treturn ret;",
                    "ret = request_firmware_direct(&firmware, paced_name, &diag->pdev->dev);\n"
                    "\tif (ret)\n\t\tgoto free_config;")
    run = re.sub(r"\b(config|group)\.", r"\1->", run)
    run = configure(run, r"paced_firmware_group\(firmware, input_limit, &group\)",
                    "paced_firmware_group(firmware, input_limit, group)")
    run = configure(run, r"hk_scheduler_init\(&scheduler, &config\)", "hk_scheduler_init(&scheduler, config)")
    run = configure(run, r"\trelease_firmware\(firmware\);\n\treturn ret;",
                    "\trelease_firmware(firmware);\nfree_config:\n\tkfree(config);\n\tkfree(group);\n\treturn ret;")
    return prefix + separator + run


def prepare_camera_native(fixture, board_preparation, model_receipt, output, *, seconds=SECONDS,
                          full_clip_source=None, ffmpeg="ffmpeg", dec265="dec265"):
    require(not output.exists() and not output.is_symlink(), f"output already exists: {output}")
    fixture_manifest = fixture / "manifest.json"
    manifest = json.loads(fixture_manifest.read_text())
    board = json.loads(board_preparation.read_text())
    model = json.loads(model_receipt.read_text())
    persona = manifest["persona_id"]
    route, profile_name, group, max_output = ROUTES[persona]
    distinct = 6
    if seconds == 600:
        require(persona == 4, "the sixty-picture qualification profile is specific to HEVC")
        group = distinct = 60
    else:
        require(seconds == SECONDS, "unsupported native camera duration")
    release_count = seconds * FPS
    base_id = board["expected_base_id"]
    profile = json.loads((PROFILES / "profiles.json").read_text())[profile_name]
    projection = {}
    if full_clip_source is not None:
        require(persona == 4 and seconds == 600, "the complete clip projection is specific to sustained HEVC")
        from project_p4_camera_prefix import project_full_model
        model, projection = project_full_model(full_clip_source, manifest, board_preparation, model_receipt, ffmpeg, dec265)
    require(model["route"] == route and model["physical_hardware"] is False and model["base_id"] == base_id and
            board.get("boot_persona_id", persona) == persona and model["frames"] == group and
            model["release_hz"] == FPS and model["fps_first_to_last"] > 30 and model["misses_50ms"] == 0 and
            model["distinct_source_pictures"] == len(manifest["frames"]) == distinct and
            manifest["input_size"] == [3840, 2160] and manifest["output_size"] == [1920, 1080],
            "a matching native board-top model, cadence and source geometry are required")
    if persona == 4:
        require(board["minimum_configured_read_request_bytes"] == 256, "the P4 host requires 256-byte PCIe reads")

    inputs, outputs = [], []
    for index, row in enumerate(manifest["frames"]):
        packet, oracle = frame_paths(fixture, persona, index)
        for path, maximum, kind, payload in ((packet, INPUT_LIMIT, "input", inputs),
                                               (oracle, max_output, "output", outputs)):
            require(path.stat().st_size == row[f"{kind}_bytes"] and 0 < path.stat().st_size <= maximum,
                    f"invalid {kind} extent at sequence {index}")
            data = path.read_bytes()
            require(sha256(data).hexdigest() == row[f"{kind}_sha256"],
                    f"{kind} digest differs at sequence {index}")
            payload.append(data)
        require(type(row["random_access"]) is int and row["random_access"] == 1 and
                row["keyframe"] == int(persona == 4 or index % 3 == 0), f"frame flags diverge at sequence {index}")

    repeats = group // len(inputs)
    inputs *= repeats
    outputs *= repeats
    input_digests = [row["input_sha256"] for row in manifest["frames"]]
    require(len(set(input_digests)) == distinct, "native camera group repeats original pictures")
    require(model["original_packet_sha256"] == input_digests and model["submitted_packet_sha256"] == input_digests * repeats,
            "original camera packet digests differ from the native board-top input")
    capture_sha = sha256(b"".join(outputs)).hexdigest()
    require(model["capture_sha256"] == capture_sha, "encoded native group differs from the model capture")
    decoders = model["stock_decoder_i420_sha256"]
    require(decoders.keys() == manifest["i420_sha256"].keys() and len(set(decoders.values())) == 1,
            "independent native model decoders disagree")
    firmware = pack(f"<8s{group * 2}I", b"HWPFX001", *map(len, inputs + outputs))
    firmware += b"".join(part for picture in zip(inputs, outputs, strict=True) for part in picture)
    firmware_sha = sha256(firmware).hexdigest()
    firmware_leaf = f"blackmagic-prores-lt-{route}-{group}.hwp"

    with TemporaryDirectory(prefix="hawkeye-prores-native-", dir=output.parent) as temporary:
        staged = Path(temporary) / "profile"
        prepare(profile, staged)
        model_sha = digest(model_receipt)
        if projection:
            require(model_sha == projection["source_model_receipt_sha256"], "the full P4 model receipt changed during projection")
        record = {
            "scope": "bounded native PCIe replay, pending timing and physical qualification",
            "persona_id": persona, "group": group, "distinct_source_pictures": distinct,
            "duration_seconds": seconds, "release_fps": FPS, "release_count": release_count,
            "base_id": base_id, "minimum_configured_read_request_bytes": board.get("minimum_configured_read_request_bytes", 128),
            "fixture_manifest_sha256": digest(fixture_manifest), "model_receipt_sha256": model_sha,
            "source_sha256": manifest["source_sha256"], "capture_sha256": capture_sha,
            "source_time_base": manifest["time_base"], "scaled_surface_model_sha256": manifest["scaled_surface_sha256"],
            "stock_decoder_i420_sha256": decoders, "firmware": f"hawkeye/{firmware_leaf}",
            "native_timestamps": "paced test descriptors use sequence as PTS and DTS",
            "frames": [{"fixture_index": index, "original_index": index % len(manifest["frames"]),
                        "source_pts": row["pts"], "source_dts": row["dts"], "duration": row["duration"],
                        "input_bytes": row["input_bytes"], "input_sha256": row["input_sha256"],
                        "output_bytes": row["output_bytes"], "output_sha256": row["output_sha256"]}
                       for index, row in enumerate(manifest["frames"] * repeats)],
            **projection,
        }
        native_manifest = staged / "native-fixture.json"
        native_manifest.write_text(json.dumps(record, indent=2) + "\n")
        manifest_sha = digest(native_manifest)
        module_path = staged / "hawkeye_native_diag.c"
        module = module_path.read_text()
        module = configure(module, r"(?m)^#define PACED_FIRMWARE_BYTES \d+U$",
                           f"#define PACED_FIRMWARE_BYTES {len(firmware)}U")
        module = configure(module, r"expected_sha256\[SHA256_DIGEST_SIZE\] = \{[^}]+\};",
                           f"expected_sha256[SHA256_DIGEST_SIZE] = {c_array(firmware_sha)};")
        module = configure(module, re.escape(profile["firmware_name"]), record["firmware"])
        module = configure(module, r"\(paced_seconds != 3 && paced_seconds != 600\)", f"paced_seconds != {seconds}")
        if group == 60:
            module = configure(module, r"(?m)^#define PACED_GROUP 12U$", "#define PACED_GROUP 60U")
            scheduler_path = staged / "hawkeye_paced_two_slot.h"
            scheduler = configure(scheduler_path.read_text(), r"(?m)^#define HK_GROUP 12U$", "#define HK_GROUP 60U")
            scheduler_path.write_text(scheduler)
        module_path.write_text(module)
        if persona == 4:
            header_path = staged / "hawkeye_paced_two_slot_linux.h"
            header = header_path.read_text()
            if group == 60:
                header = allocate_large_group(header)
            header = configure(header, r"pcm_manifest_sha256\[32\] = \{[^}]+\};",
                               f"pcm_manifest_sha256[32] = {c_array(manifest_sha)};")
            hash_rows = ",\n\t".join(c_array(row["output_sha256"]) for row in record["frames"])
            header = configure(header, r"pcm_oracle_sha256\[HK_GROUP\]\[32\] = \{[\s\S]+?\n\};",
                               f"pcm_oracle_sha256[HK_GROUP][32] = {{\n\t{hash_rows},\n}};")
            capture_limit = 84 + release_count * 92 + sum(map(len, outputs))
            header = configure(header, r"if \(extent > \d+U\)", f"if (extent > {capture_limit}U)")
            header_path.write_text(header)
            record["compact_capture_limit"] = capture_limit
        (staged / firmware_leaf).write_bytes(firmware)
        host_record = staged / "host-source.json"
        record["manifest_sha256"] = manifest_sha
        record["sources"] = {path.name: digest(path) for path in sorted(staged.iterdir()) if path != host_record}
        host_record.write_text(json.dumps(record, indent=2) + "\n")
        staged.rename(output)
    return output / "host-source.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("camera_fixture", "board_preparation", "model_receipt", "output"):
        parser.add_argument(argument, type=Path)
    parser.add_argument("--seconds", type=int, choices=(SECONDS, 600), default=SECONDS,
                        help="qualify P4 for ten minutes with a matched sixty-picture group")
    parser.add_argument("--full-clip-source", type=Path, help="original 135-packet fixture for a completed P4 model")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--dec265", default="dec265")
    args = parser.parse_args()
    print(prepare_camera_native(args.camera_fixture, args.board_preparation, args.model_receipt, args.output,
                                seconds=args.seconds, full_clip_source=args.full_clip_source,
                                ffmpeg=args.ffmpeg, dec265=args.dec265))


if __name__ == "__main__":
    main()
