#!/usr/bin/env python3
"""Record and check base and persona artifact hashes for an offline PR bundle."""

import argparse
import hashlib
import json
from pathlib import Path
import re


DEVICE = "10AX048E4F29E3SG"
SCHEMA = 1
BASE_FIELDS = ("device", "base_revision", "base_build_id", "interface_version", "quartus")


def digest(path):
    with path.open("rb") as source:
        if not source.read(1):
            raise ValueError(f"empty artifact: {path}")
        source.seek(0)
        return hashlib.file_digest(source, "sha256").hexdigest()


def artifact(root, path):
    path = path.resolve(strict=True)
    return {"path": path.relative_to(root).as_posix(), "sha256": digest(path)}


def check_artifact(root, entry):
    path = root / entry["path"]
    actual = artifact(root, path)
    if actual != entry:
        raise ValueError(f"artifact metadata or SHA-256 mismatch: {path}")


def require_uint32(value, name):
    if type(value) is not int or not 0 < value < (1 << 32):
        raise ValueError(f"{name} must be a positive 32-bit integer")


def check_base_fields(metadata):
    for key in ("base_revision", "quartus"):
        if not metadata[key].strip():
            raise ValueError(f"{key} is required")
    if not re.fullmatch(r"[0-9a-f]{64}", metadata["base_build_id"]):
        raise ValueError("base_build_id must be 64 lowercase hexadecimal digits")
    require_uint32(metadata["interface_version"], "interface_version")


def check_persona_fields(metadata):
    require_uint32(metadata["persona_id"], "persona_id")
    if type(metadata["stream_count"]) is not int or metadata["stream_count"] not in (1, 2):
        raise ValueError("stream_count must be 1 or 2")
    if type(metadata["clock_hz"]) is not int or metadata["clock_hz"] < 1:
        raise ValueError("clock_hz must be positive")
    for key in ("persona_revision", "codec_settings"):
        if not metadata[key].strip():
            raise ValueError(f"{key} is required")


def read_manifest(path, kind):
    metadata = json.loads(path.read_text(encoding="utf-8"))
    if (metadata["schema"] != SCHEMA or metadata["kind"] != kind
            or metadata["device"] != DEVICE):
        raise ValueError(f"wrong schema, kind, or device: {path}")
    check_base_fields(metadata)
    return metadata


def read_base(path):
    metadata = read_manifest(path, "base")
    root = path.resolve().parent
    for key in ("full_image", "static_qdb", "fit_report", "timing_report"):
        check_artifact(root, metadata[key])
    return metadata


def create_base(args):
    root = args.manifest.resolve().parent
    metadata = {
        "schema": SCHEMA,
        "kind": "base",
        "device": DEVICE,
        "base_revision": args.revision,
        "base_build_id": args.build_id,
        "interface_version": args.interface_version,
        "quartus": args.quartus,
        "full_image": artifact(root, args.full_image),
        "static_qdb": artifact(root, args.static_qdb),
        "fit_report": artifact(root, args.fit_report),
        "timing_report": artifact(root, args.timing_report),
    }
    check_base_fields(metadata)
    return metadata


def create_persona(args):
    base = read_base(args.base)
    root = args.manifest.resolve().parent
    qdb_digest = digest(args.imported_qdb)
    if qdb_digest != base["static_qdb"]["sha256"]:
        raise ValueError("implementation's imported QDB differs from the base static QDB")
    metadata = {field: base[field] for field in BASE_FIELDS}
    metadata.update({
        "schema": SCHEMA,
        "kind": "persona",
        "base_full_image_sha256": base["full_image"]["sha256"],
        "static_qdb_sha256": qdb_digest,
        "persona_revision": args.revision,
        "persona_id": args.persona_id,
        "stream_count": args.stream_count,
        "clock_hz": args.clock_hz,
        "codec_settings": args.codec_settings,
        "partial_image": artifact(root, args.partial_image),
        "fit_report": artifact(root, args.fit_report),
        "timing_report": artifact(root, args.timing_report),
    })
    check_persona_fields(metadata)
    return metadata


def verify(base_path, persona_path):
    base = read_base(base_path)
    persona = read_manifest(persona_path, "persona")
    for field in BASE_FIELDS:
        if base[field] != persona[field]:
            raise ValueError(f"incompatible base and persona: {field}")
    if (base["full_image"]["sha256"] != persona["base_full_image_sha256"]
            or base["static_qdb"]["sha256"] != persona["static_qdb_sha256"]):
        raise ValueError("incompatible base image or static QDB hash")
    check_persona_fields(persona)
    root = persona_path.resolve().parent
    for key in ("partial_image", "fit_report", "timing_report"):
        check_artifact(root, persona[key])
    return persona


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    base = commands.add_parser("base")
    persona = commands.add_parser("persona")
    check = commands.add_parser("verify")
    for command in (base, persona):
        command.add_argument("manifest", type=Path)
        command.add_argument("--revision", required=True)
        command.add_argument("--fit-report", type=Path, required=True)
        command.add_argument("--timing-report", type=Path, required=True)
    base.add_argument("--build-id", required=True)
    base.add_argument("--interface-version", type=int, required=True)
    base.add_argument("--quartus", required=True)
    base.add_argument("--full-image", type=Path, required=True)
    base.add_argument("--static-qdb", type=Path, required=True)
    persona.add_argument("--base", type=Path, required=True)
    persona.add_argument("--persona-id", type=int, required=True)
    persona.add_argument("--stream-count", type=int, required=True)
    persona.add_argument("--clock-hz", type=int, required=True)
    persona.add_argument("--codec-settings", required=True)
    persona.add_argument("--imported-qdb", type=Path, required=True)
    persona.add_argument("--partial-image", type=Path, required=True)
    check.add_argument("base", type=Path)
    check.add_argument("persona", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "verify":
            result = verify(args.base, args.persona)
            metadata = {
                "base_build_id": result["base_build_id"],
                "interface_version": result["interface_version"],
                "persona_id": result["persona_id"],
                "partial_image_sha256": result["partial_image"]["sha256"],
            }
            print(json.dumps(metadata, indent=2))
            return
        create = create_base if args.command == "base" else create_persona
        metadata = create(args)
        with args.manifest.open("x", encoding="utf-8") as output:
            json.dump(metadata, output, indent=2, sort_keys=True)
            output.write("\n")
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
        parser.exit(status=1, message=f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
