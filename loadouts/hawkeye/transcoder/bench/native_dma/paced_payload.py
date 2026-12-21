#!/usr/bin/env python3
"""Pack the approved 1080p workload and convert native DMA captures to paced traces."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from struct import Struct


FPS = 32
GROUP = 6
MAX_SECONDS = 600
MAX_CAPTURE_BYTES = 64 * 1024 * 1024
PERIOD_NS = 1_000_000_000 // FPS
APPROVED_MANIFEST = "cae00625f9eb68437e00130172790e8510cf9816f1eb2789167db428c75b8713"
APPROVED_FIRMWARE = "a96e949ecb908fabd52425cb6e715846e1e667cf0c1604da81784593854f3132"
FIRMWARE = Struct("<8s6I6I")
HEADER = Struct("<8sIIQQ")
PICTURE = Struct("<II4Q")


def approved_group(bundle):
    contents = (bundle / "manifest.json").read_bytes()
    if sha256(contents).hexdigest() != APPROVED_MANIFEST:
        raise ValueError("expected the pinned held-out ProRes to AV1 bundle")
    source = json.loads(contents)
    if len(source["frames"]) != GROUP:
        raise ValueError("expected six approved pictures")
    assets = []
    frames = []
    for index, expected in enumerate(source["frames"]):
        packet = (bundle / f"frame-{index}.prores").read_bytes()
        oracle = (bundle / f"frame-{index}.obu").read_bytes()
        for kind, data in (("input", packet), ("output", oracle)):
            if len(data) != expected[f"{kind}_bytes"] or sha256(data).hexdigest() != expected[f"{kind}_sha256"]:
                raise ValueError(f"approved {kind} changed at picture {index}")
        keyframe = index % 3 == 0
        frames.append({**expected, "random_access": keyframe, "keyframe": keyframe})
        assets.append((packet, oracle))
    manifest = {**source, "frames": frames, "persona_id": 1, "source_manifest_sha256": APPROVED_MANIFEST}
    return manifest, assets


def stage(bundle, output):
    manifest, assets = approved_group(bundle)
    header = FIRMWARE.pack(b"HWPFX001", *(len(packet) for packet, _ in assets),
                           *(len(oracle) for _, oracle in assets))
    firmware = header + b"".join(data for pair in assets for data in pair)
    if sha256(firmware).hexdigest() != APPROVED_FIRMWARE:
        raise ValueError("packed firmware differs from the module's approved fixture")
    output.mkdir(parents=True)
    (output / "prores-av1-6.hwp").write_bytes(firmware)
    manifest["paced_firmware_sha256"] = APPROVED_FIRMWARE
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def convert(bundle, capture, output, transport):
    manifest, assets = approved_group(bundle)
    if not HEADER.size <= capture.stat().st_size <= MAX_CAPTURE_BYTES:
        raise ValueError("invalid paced capture extent")
    raw = memoryview(capture.read_bytes())
    magic, pictures, group_pictures, start_ns, drained_ns = HEADER.unpack_from(raw)
    if (magic != b"HWPTR001" or group_pictures != GROUP or not start_ns
            or pictures < FPS * 3 or pictures > FPS * MAX_SECONDS or pictures % (FPS * 3)):
        raise ValueError("invalid paced capture header")
    header = {
        "scheduled_fps": FPS,
        "output_size": [1920, 1080],
        "persona_id": 1,
        "release_clock": "CLOCK_MONOTONIC",
        "start_ns": start_ns,
        "drained_ns": drained_ns,
        "outstanding_at_drain": 0,
        "transport": transport,
        "routed_timing_pass": False,
        "capture_sha256": sha256(raw).hexdigest(),
        "firmware_sha256": APPROVED_FIRMWARE,
    }
    cursor = HEADER.size
    previous_done = start_ns
    rows = []
    encoded = []
    for sequence in range(pictures):
        fixture_index = sequence % GROUP
        if cursor + PICTURE.size > len(raw):
            raise ValueError(f"truncated observation at picture {sequence}")
        tag, extent, uploaded, submitted, fenced, done = PICTURE.unpack_from(raw, cursor)
        cursor += PICTURE.size
        fixture = manifest["frames"][fixture_index]
        if tag != sequence or extent != fixture["output_bytes"] or cursor + extent > len(raw):
            raise ValueError(f"incorrect capture tag or extent at picture {sequence}")
        data = raw[cursor:cursor + extent]
        if data != assets[fixture_index][1]:
            raise ValueError(f"captured AV1 differs from the byte oracle at picture {sequence}")
        release = start_ns + sequence * PERIOD_NS
        if max(release, previous_done) > uploaded or not uploaded <= submitted <= fenced <= done or done <= previous_done:
            raise ValueError(f"invalid serial stage boundaries at picture {sequence}")
        rows.append({
            "sequence": sequence,
            "fixture_index": fixture_index,
            "input_bytes": fixture["input_bytes"],
            "input_sha256": fixture["input_sha256"],
            "output_bytes": extent,
            "output_sha256": sha256(data).hexdigest(),
            "pts": sequence,
            "dts": sequence,
            "scheduled_release_ns": release,
            "uploaded_ns": uploaded,
            "submitted_ns": submitted,
            "fenced_ns": fenced,
            "host_complete_ns": done,
        })
        encoded.append(data)
        previous_done = done
        cursor += extent
    if cursor != len(raw) or drained_ns < previous_done:
        raise ValueError("capture has trailing bytes or an invalid drain boundary")
    output.mkdir(parents=True)
    with (output / "trace.jsonl").open("x") as trace:
        for row in (header, *rows):
            trace.write(json.dumps(row, separators=(",", ":")) + "\n")
    with (output / "capture.obu").open("xb") as stream:
        stream.writelines(encoded)
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return header, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pack = commands.add_parser("stage")
    pack.add_argument("bundle", type=Path)
    pack.add_argument("output", type=Path)
    inspect = commands.add_parser("capture")
    inspect.add_argument("bundle", type=Path)
    inspect.add_argument("capture", type=Path)
    inspect.add_argument("output", type=Path)
    inspect.add_argument("--transport", choices=("pcie-dma", "mock"), required=True)
    args = parser.parse_args()
    try:
        if args.command == "stage":
            stage(args.bundle, args.output)
        else:
            convert(args.bundle, args.capture, args.output, args.transport)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
