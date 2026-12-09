"""Verify retained fixed-mode header shapes and package a continuous Q96 playlist."""

import argparse
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import struct

from grid_model import leb128

WIDTH, CODED_HEIGHT, RENDER_HEIGHT = 1920, 1088, 1080
TILE_CAPACITY = 65536
OUTPUT_CAPACITY = 192 * 1024
CODED_BYTES = WIDTH * CODED_HEIGHT * 3 // 2
TILE_WIDTHS = {2: (1024, 896), 4: (512, 512, 448, 448)}


def read_leb128(data, start):
    value = 0
    for index in range(start, min(start+8, len(data))):
        byte = data[index]
        value |= (byte & 127) << ((index-start)*7)
        if byte < 128:
            return value, index+1
    raise ValueError("Invalid retained frame OBU LEB128 length")


def read_tiles(directory, index, tile_count):
    tiles = tuple((directory / f"tile-{index}-{column}.bin").read_bytes() for column in range(tile_count))
    if not all(tiles):
        raise ValueError(f"Empty tile in picture {index}")
    return tiles


def tile_payload(tiles):
    return b"".join((len(tile) - 1).to_bytes(3, "little") + tile for tile in tiles[:-1]) + tiles[-1]


def template(retained, index):
    raw = (retained / f"rtl-{index}.obu").read_bytes()
    tiles = tile_payload(read_tiles(retained, index, 2))
    frame_header = 15 if index == 0 else 2
    if raw[:2] != b"\x12\x00" or raw[frame_header] != 0x32:
        raise ValueError("Retained temporal delimiter or frame OBU marker changed")
    if index == 0 and raw[2:4] != b"\x0a\x0b":
        raise ValueError("Retained sequence header marker changed")
    size, payload = read_leb128(raw, frame_header+1)
    tile_start = len(raw) - len(tiles)
    if payload >= tile_start or size != len(raw) - payload or not raw.endswith(tiles):
        raise ValueError("Retained AV1 frame packaging changed")
    return raw[:frame_header+1], raw[payload:tile_start]


def tile_info(tile_count):
    def ns(value, choices):
        if choices == 1:
            return ""
        width = (choices - 1).bit_length()
        cutoff = (1 << width) - choices
        if value < cutoff:
            return f"{value:0{width-1}b}"
        return f"{value+cutoff:0{width}b}"

    bits = "0"  # Nonuniform tile spacing.
    remaining = WIDTH // 64
    for tile_width in TILE_WIDTHS[tile_count]:
        columns = tile_width // 64
        bits += ns(columns - 1, remaining)
        remaining -= columns
    rows = CODED_HEIGHT // 64
    return bits + ns(rows - 1, rows) + "0" * (tile_count.bit_length() - 1) + "10"


def four_column_header(header, keyframe):
    # The retained fixed-mode templates have fixed tile_info offsets. Keep the
    # rest of the uncompressed header and restore byte alignment and tile start.
    offset, end = (40, 90) if keyframe else (75, 133)
    bits = f"{int.from_bytes(header, 'big'):0{len(header)*8}b}"
    old = tile_info(2)
    next_field = offset + len(old)
    if bits[offset:next_field] != old or bits[next_field:next_field+8] != f"{96:08b}" or "1" in bits[end:]:
        raise ValueError("Unrecognized Q96 tile_info template")
    updated = bits[:offset] + tile_info(4) + bits[next_field:end]
    updated += "0" * (-len(updated) % 8)
    return int(updated, 2).to_bytes(len(updated) // 8, "big") + b"\0"


def verify_prefix(fixture, retained, packets, tile_count):
    for index in range(3):
        packet_name = f"packet-{index}.icpf"
        if (fixture / packet_name).read_bytes() != (packets / packet_name).read_bytes():
            raise ValueError(f"First three packets differ on {packet_name}")
        if tile_count == 2:
            for filename in (f"rtl-{index}.obu", f"tile-{index}-0.bin", f"tile-{index}-1.bin"):
                if (fixture / filename).read_bytes() != (retained / filename).read_bytes():
                    raise ValueError(f"First three pictures differ on {filename}")
    rasters = [(packets, "reference.i420", 3*WIDTH*RENDER_HEIGHT*3//2)]
    if tile_count == 2:
        rasters.append((retained, "tile-recon.i420", 3*CODED_BYTES))
    for directory, filename, size in rasters:
        expected = (directory / filename).read_bytes()
        with (fixture / filename).open("rb") as source:
            if len(expected) != size or source.read(size) != expected:
                raise ValueError(f"First three pictures differ on {filename}")
    for filename in ("fixed-cdfs.hex", "quant.txt"):
        if (fixture / filename).read_bytes() != (retained / filename).read_bytes():
            raise ValueError(f"Oracle assets differ on {filename}")


def package(fixture, retained, reference_packets, tile_count=2):
    key, inter, next_inter = [template(retained, index) for index in range(3)]
    if inter != next_inter:
        raise ValueError("The retained inter header varies with frame index")
    if tile_count == 4:
        key = key[0], four_column_header(key[1], keyframe=True)
        inter = inter[0], four_column_header(inter[1], keyframe=False)
    provenance = json.loads((fixture / "source.json").read_text())
    rate = Fraction(provenance["stream"]["avg_frame_rate"])
    if rate <= 0:
        raise ValueError("Input stream has no valid average frame rate")
    packets = provenance["packets"]
    frames = len(packets)
    reconstruction = fixture / "tile-recon.i420"
    if reconstruction.stat().st_size != frames * CODED_BYTES:
        raise ValueError("Continuous oracle reconstruction size disagrees with input frames")
    records = []
    with ((fixture / "reference.obu").open("wb") as stream,
          (fixture / "reference.ivf").open("wb") as ivf,
          (fixture / "frames.csv").open("w", newline="") as csv_file):
        ivf.write(struct.pack("<4sHH4sHHIIII", b"DKIF", 0, 32, b"AV01", WIDTH, CODED_HEIGHT,
                              rate.numerator, rate.denominator, frames, 0))
        writer = csv.writer(csv_file)
        writer.writerow(("index", "input_bytes", "output_bytes", "input_cycle", "keyframe", "reserved0", "reserved1"))
        for index, packet in enumerate(packets):
            source = (fixture / f"packet-{index}.icpf").read_bytes()
            tiles = read_tiles(fixture, index, tile_count)
            prefix, header = key if index == 0 else inter
            body = header + tile_payload(tiles)
            obu = prefix + leb128(len(body)) + body
            (fixture / f"rtl-{index}.obu").write_bytes(obu)
            stream.write(obu)
            ivf.write(struct.pack("<IQ", len(obu), index))
            ivf.write(obu)
            writer.writerow((index, len(source), len(obu), 0, int(index == 0), 0, 0))
            records.append({
                "frame": index,
                "keyframe": index == 0,
                "input_bytes": len(source),
                "input_sha256": hashlib.sha256(source).hexdigest(),
                "source_pts": packet.get("pts"),
                "source_pts_seconds": packet.get("pts_time"),
                "av1_bytes": len(obu),
                "av1_sha256": hashlib.sha256(obu).hexdigest(),
                "tile_bytes": [len(tile) for tile in tiles],
            })

    verify_prefix(fixture, retained, reference_packets, tile_count)
    unique_packets = len({record["input_sha256"] for record in records})
    overflow = [{"frame": record["frame"], "tile": tile, "bytes": size}
                for record in records for tile, size in enumerate(record["tile_bytes"]) if size > TILE_CAPACITY]
    output_overflow = [record["frame"] for record in records if record["av1_bytes"] > OUTPUT_CAPACITY]
    first_unsupported = min([entry["frame"] for entry in overflow] + output_overflow + [frames])
    au_size, au_frame = max((record["av1_bytes"], record["frame"]) for record in records)
    tile_size, tile_frame, tile_column = max((size, record["frame"], tile)
                                            for record in records for tile, size in enumerate(record["tile_bytes"]))
    summary = {
        "input": provenance["movie"],
        "profile": provenance["stream"]["profile"],
        "source_available_packets": provenance["available_packets"],
        "source_frame_rate": str(rate),
        "frame_count": frames,
        "unique_input_packets": unique_packets,
        "av1_keyframe_indices": [0],
        "qindex": 96,
        "coded_geometry": [WIDTH, CODED_HEIGHT],
        "render_geometry": [WIDTH, RENDER_HEIGHT],
        "tile_widths": TILE_WIDTHS[tile_count],
        "av1_bytes": sum(record["av1_bytes"] for record in records),
        "max_access_unit": {"frame": au_frame, "bytes": au_size},
        "max_tile": {"frame": tile_frame, "tile": tile_column, "bytes": tile_size},
        "tile_capacity": TILE_CAPACITY,
        "tile_overflows": overflow,
        "output_slot_capacity": OUTPUT_CAPACITY,
        "output_slot_overflow_frames": output_overflow,
        "hardware_fit_continuous_prefix": first_unsupported,
        "retained_input_prefix_matches": True,
    }
    if tile_count == 2:
        summary["retained_three_picture_prefix_matches"] = True
    (fixture / "frames.json").write_text(json.dumps(records, indent=2) + "\n")
    (fixture / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("AV1_CONTINUOUS_PACKAGED " + json.dumps(summary), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("fixture", type=Path)
    cli.add_argument("retained", type=Path)
    cli.add_argument("reference_packets", type=Path)
    cli.add_argument("--tile-count", type=int, choices=TILE_WIDTHS, default=2)
    args = cli.parse_args()
    package(args.fixture, args.retained, args.reference_packets, args.tile_count)
