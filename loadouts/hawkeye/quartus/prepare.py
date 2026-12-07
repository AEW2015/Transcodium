#!/usr/bin/env python3
"""Prepare a verified HawkEye transcoder source project."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil


RECIPE = Path(__file__).resolve().with_name("prores-hevc-1080p")
AVC_PROFILE = "prores-avc-1080p"
PROFILES = (RECIPE.name, AVC_PROFILE, "prores-av1-1080p", "hevc-av1-1080p",
            "avc-av1-1080p", "avc-avc-1080p", "avc-hevc-1080p", "hevc-av1-1080p-credits16",
            "hevc-av1-1080p-native-duplex", "prores-av1-1080p-native-duplex", "prores-avc-1080p-native-duplex",
            "prores-hevc-1080p-native-duplex", "avc-av1-1080p-native-duplex",
            "avc-avc-1080p-native-duplex", "avc-hevc-1080p-native-duplex",
            "hevc-avc-1080p-packed16-ref16", "hevc-avc-1080p-registered16", "hevc-avc-1080p-transport-1440",
            "hevc-hevc-1080p-transport-1440", "hevc-avc-1080p-first-au-trace", "hevc-avc-1080p-first-invalid",
            "hevc-avc-1080p-first-invalid-observer-retime",
            "hevc-avc-1080p-first-invalid-csr-relay",
            "hevc-avc-1080p-first-invalid-csr-relay-held-v3",
            "avc-av1-1440p", "prores-av1-1440p", "hevc-av1-1440p", "prores-hevc-1440p",
            "prores-avc-1440p-registered-write-fence", "avc-avc-1440p", "avc-hevc-1440p", "hevc-avc-1440p", "hevc-hevc-1440p",
            "prores-av1-1080p-native-pio-offer", "hevc-av1-1080p-native-phy-launch",
            "prores-av1-1080p-native-read-head", "hevc-av1-1080p-native-tx-credits",
            "prores-av1-1080p-native-link-pio-v2",
            "prores-av1-1080p-native-bar-write-id-v3",
            "prores-av1-1080p-native-readback-verify-v4",
            "prores-av1-1080p-native-write-admission-v5",
            "prores-av1-1080p-native-write-range-v6",
            "hevc-av1-1080p-native-lease-address",
            "hevc-av1-1080p-native-lease-address-v3",
            "hevc-av1-1080p-native-lease-address-v4",
            "hevc-av1-1080p-native-lease-address-v5",
            "hevc-av1-1080p-native-lease-address-v6",
            "hevc-av1-1080p-native-lease-address-v6-no-alias-regions",
            "hevc-av1-1080p-native-lease-address-v6-baseline-optimizer",
            "hevc-av1-1080p-native-lease-address-v6-residual-pcie",
            "hevc-av1-1080p-native-lease-address-v6-aw-link",
            "hevc-av1-1080p-native-lease-address-v6-aw-link-residual-placement",
            "hevc-av1-1080p-native-lease-address-v6-aw-link-residual-placement-rx29-valid",
            "hevc-avc-1080p-native-duplex", "hevc-hevc-1080p-native-duplex",
            "hevc-avc-1080p-native-duplex-row-register", "hevc-hevc-1080p-native-duplex-row-register",
            "hevc-avc-1080p-native-duplex-row-memory", "hevc-avc-1080p-native-duplex-octet-read",
            "hevc-hevc-1080p-native-duplex-octet-read", "hevc-hevc-1080p-native-duplex-ar-lookahead",
            "hevc-avc-1080p-native-duplex-explicit-m20k", "hevc-avc-1080p-native-duplex-ar-lookahead",
            "hevc-avc-1080p-native-duplex-band-base-c2h-validation", "hevc-avc-1080p-native-duplex-verify-response",
            "prores-av1-uhd", "prores-av1-uhd-p8", "hevc-av1-uhd", "hevc-av1-uhd-p8", "hevc-av1-uhd-native-single")
ASSET = re.compile(r"@([a-zA-Z0-9_]+)@")


def checked_file(path, expected):
    path = path.resolve(strict=True)
    with path.open("rb") as source:
        actual = hashlib.file_digest(source, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 differs for {path}. Expected {expected}, found {actual}")
    return path


def tcl_path(path):
    value = str(path)
    if "\n" in value or "\r" in value:
        raise ValueError(f"Quartus file paths must fit on one line: {path!r}")
    return '"' + re.sub(r'(["\\\[\]\$])', r"\\\1", value) + '"'


def checked_sources(recipe, manifest, common):
    sources = manifest["source_files"]
    shared = manifest.get("shared_files", {})
    if shared.keys() - sources.keys():
        raise ValueError("Shared Quartus source is absent from the recipe")
    providers = {RECIPE.name: common}
    for name, sha in manifest.get("shared_manifests", {}).items():
        if name not in PROFILES or name in (recipe.name, RECIPE.name):
            raise ValueError(f"Invalid shared Quartus recipe {name!r}")
        path = checked_file(RECIPE.with_name(name) / "manifest.json", sha)
        providers[name] = json.loads(path.read_text())
    checked = {}
    for name, sha in sources.items():
        path = recipe / name
        if name in shared:
            entry = shared[name]
            if isinstance(entry, str):
                provider, origin = RECIPE.name, entry
            else:
                provider, origin = entry["profile"], entry["path"]
            inventory = providers.get(provider, {})
            if origin in inventory.get("shared_files", {}) or inventory.get("source_files", {}).get(origin) != sha:
                raise ValueError(f"Shared Quartus source {name!r} differs from {provider}/{origin}")
            path = RECIPE.with_name(provider) / origin
        checked[name] = checked_file(path, sha)
    return checked


def prepare(assets, output, profile=RECIPE.name):
    if profile not in PROFILES:
        raise ValueError(f"Unknown HawkEye profile {profile!r}")
    manifest_path = RECIPE / "manifest.json"
    common = json.loads(manifest_path.read_text())
    recipe = RECIPE.with_name(profile)
    manifest = json.loads((recipe / "manifest.json").read_text()) if recipe != RECIPE else common
    if recipe != RECIPE:
        checked_file(manifest_path, manifest["base_manifest_sha256"])
    if profile == AVC_PROFILE:
        overlay = manifest["source_files"]
        if manifest["base_profile"] != RECIPE.name or not overlay or overlay.keys() - common["source_files"].keys():
            raise ValueError("AVC overlay must replace files from the common recipe")
        checked = {name: checked_file(RECIPE / name, sha) for name, sha in common["source_files"].items()}
        checked.update({name: checked_file(recipe / name, sha) for name, sha in overlay.items()})
        manifest = common
    else:
        checked = checked_sources(recipe, manifest, common)
    external = {
        token: checked_file(assets / spec["filename"], spec["sha256"])
        for token, spec in manifest["external_assets"].items()
    }
    project = manifest["project"]
    template_name = f"{project}.qsf.in"
    template = checked.pop(template_name).read_text()
    if set(ASSET.findall(template)) != external.keys():
        raise ValueError("Quartus template and external asset inventory disagree")
    qsf = ASSET.sub(lambda match: tcl_path(external[match[1]]), template)
    output.mkdir(parents=True)
    for name, source in checked.items():
        destination = output / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    (output / f"{project}.qsf").write_text(qsf)
    return output / f"{project}.qpf"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assets", type=Path, help="directory containing the checked Quartus assets or symlinks")
    parser.add_argument("output", type=Path, help="new directory for the materialized project")
    parser.add_argument("--profile", choices=PROFILES, default=RECIPE.name,
                        help="transcoder recipe, defaults to prores-hevc-1080p")
    args = parser.parse_args()
    try:
        print(prepare(args.assets, args.output, args.profile))
    except (OSError, ValueError) as exception:
        parser.exit(1, f"{parser.prog}: {exception}\n")


if __name__ == "__main__":
    main()
