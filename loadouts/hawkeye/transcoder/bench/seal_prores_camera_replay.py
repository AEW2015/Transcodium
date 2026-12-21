#!/usr/bin/env python3
"""Seal original camera packets and qualified reference bytes for HawkEye smoke replay."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from farm_bar0_smoke import frame_paths
from prepare_prores_camera_input import UHD, digest
from prepare_smoke_bundle import compile_replay


ROUTES = {1: ("av1", "obu", "av1", 65536), 4: ("hevc", "hevc", "pcm1080", 0x4C0000)}


def seal(inputs, oracles, output, persona):
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    input_manifest = inputs / "input-manifest.json"
    reference_receipt = oracles / "result.json"
    source = json.loads(input_manifest.read_text())
    reference = json.loads(reference_receipt.read_text())
    codec, extension, layout, capacity = ROUTES[persona]
    route = reference[codec]
    count = reference["frames"]
    if (source["geometry"] != list(UHD) or source["codec"] != "prores" or
            type(count) is not int or not 1 <= count <= len(source["frames"]) or len(route["frames"]) != count):
        raise ValueError("oracle frame count or original ProRes geometry differs from the input inventory")

    with TemporaryDirectory(prefix="hawkeye-prores-smoke-", dir=output.parent) as temporary:
        staged = Path(temporary) / "bundle"
        staged.mkdir(mode=0o700)
        manifest = {
            "schema": 1, "persona_id": persona, "generation": 1, "stream": 0, "layout": layout,
            "output_size": [1920, 1080], "input_size": list(UHD), "time_base": source["time_base"],
            "input_source": source["input_source"], "source_sha256": source["source_sha256"],
            "fixture_manifest_sha256": digest(input_manifest), "rtl_oracle_receipt_sha256": digest(reference_receipt),
            "scaled_surface_sha256": reference["capture_sha256"],
            "qualification": "offline expected outputs, pending matching routed hardware capture",
            "frames": [],
        }
        stream_hash = sha256()
        for sequence, (row, result) in enumerate(zip(source["frames"][:count], route["frames"], strict=True)):
            packet, oracle = frame_paths(staged, persona, sequence)
            camera_packet = inputs / packet.name
            oracle_packet = oracles / f"frame-{sequence}.prores"
            encoded_packet = oracles / f"frame-{sequence}.{extension}"
            copyfile(camera_packet, packet)
            encoded = encoded_packet.read_bytes()
            encoded_hash = sha256(encoded).hexdigest()
            if (packet.stat().st_size != row["input_bytes"] or digest(packet) != row["input_sha256"] or
                    digest(oracle_packet) != row["input_sha256"] or result["frame"] != sequence or
                    result["bytes"] != len(encoded) or not 0 < len(encoded) <= capacity or
                    result["sha256"] != encoded_hash or row["random_access"] != 1):
                raise ValueError(f"original input, oracle or expected extent differs at sequence {sequence}")
            if any(type(row[field]) is not int or row[field] < 0 for field in ("pts", "dts")):
                raise ValueError(f"invalid original PTS or DTS at sequence {sequence}")
            stream_hash.update(encoded)
            oracle.write_bytes(encoded)
            manifest["frames"].append({
                **row, "input": packet.name, "random_access": 1,
                "keyframe": int(codec == "hevc" or sequence % 3 == 0),
                "encoded_bytes": len(encoded), "capture_sha256": encoded_hash,
                "output_bytes": len(encoded), "output_sha256": encoded_hash,
            })
        if stream_hash.hexdigest() != route["elementary_sha256"]:
            raise ValueError("assembled elementary stream differs from the oracle receipt")
        decoders = ("libdav1d", "libaom-av1") if codec == "av1" else ("ffmpeg", "libde265")
        manifest.update(capture_sha256=stream_hash.hexdigest(),
                        i420_sha256=dict.fromkeys(decoders, route["decoded_i420_sha256"]),
                        bar_replay_sha256=compile_replay(staged))
        (staged / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        staged.rename(output)
    return output / "manifest.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original_packets", type=Path)
    parser.add_argument("encoded_oracles", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--persona", type=int, required=True, choices=ROUTES)
    args = parser.parse_args()
    print(seal(args.original_packets, args.encoded_oracles, args.output, args.persona))


if __name__ == "__main__":
    main()
