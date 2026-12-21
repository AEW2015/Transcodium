#!/usr/bin/env python3
"""Package the original Sony compressed access units for a native UHD decoder."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


SONY_SHA256 = "9343f4e3b636fe0f972086d8b4d804793d05a231d959b0ad085b1fa8b8c1a298"
START = b"\x00\x00\x00\x01"


def boxes(file, start, end):
    while start < end:
        file.seek(start)
        header = file.read(8)
        if len(header) != 8:
            raise ValueError("truncated MP4 box")
        size, tag, header_size = int.from_bytes(header[:4], "big"), header[4:], 8
        if size == 1:
            large = file.read(8)
            if len(large) != 8:
                raise ValueError("truncated large MP4 box")
            size, header_size = int.from_bytes(large, "big"), 16
        elif size == 0:
            size = end - start
        if not header_size <= size <= end - start:
            raise ValueError("invalid MP4 box extent")
        yield tag, start + header_size, start + size
        start += size


def only_box(file, bounds, tag):
    matches = [(lo, hi) for name, lo, hi in boxes(file, *bounds) if name == tag]
    if len(matches) != 1:
        raise ValueError(f"expected one {tag!r} box, found {len(matches)}")
    return matches[0]


def container_config(source):
    with source.open("rb") as file:
        movie = only_box(file, (0, source.stat().st_size), b"moov")
        videos = []
        for tag, lo, hi in boxes(file, *movie):
            if tag != b"trak":
                continue
            media = only_box(file, (lo, hi), b"mdia")
            header, end = only_box(file, media, b"hdlr")
            if end - header < 12:
                raise ValueError("short track handler")
            file.seek(header + 8)
            if file.read(4) == b"vide":
                videos.append(media)
        if len(videos) != 1:
            raise ValueError("expected the original clip's single video track")
        info = only_box(file, videos[0], b"minf")
        table = only_box(file, info, b"stbl")
        lo, hi = only_box(file, table, b"stsd")
        file.seek(lo + 4)
        if hi - lo < 8 or file.read(4) != b"\x00\x00\x00\x01":
            raise ValueError("expected one video sample description")
        entry, end = only_box(file, (lo + 8, hi), b"avc1")
        if end - entry < 78:
            raise ValueError("short AVC visual sample entry")
        config, end = only_box(file, (entry + 78, end), b"avcC")
        file.seek(config)
        return file.read(end - config)


def nals(data, offset, field_bytes, count=None):
    result = []
    while offset < len(data) and (count is None or len(result) < count):
        extent = offset + field_bytes
        size = int.from_bytes(data[offset:extent], "big")
        if not size or extent + size > len(data):
            raise ValueError("invalid AVC NAL length")
        nal = data[extent:extent + size]
        if nal[0] & 0x80:
            raise ValueError("forbidden AVC NAL bit")
        result.append(nal)
        offset = extent + size
    if count is not None and len(result) != count:
        raise ValueError("incomplete AVC parameter set")
    return result, offset


def config_nals(config):
    if len(config) < 7 or config[:4] != bytes((1, 100, 0, 51)):
        raise ValueError("expected the original Sony High-profile level 5.1 configuration")
    length_size = 1 + (config[4] & 3)
    sps, end = nals(config, 6, 2, config[5] & 31)
    if end == len(config):
        raise ValueError("missing PPS configuration")
    pps, end = nals(config, end + 1, 2, config[end])
    if not sps or not pps or any(n[0] & 31 != 7 for n in sps) or any(n[0] & 31 != 8 for n in pps):
        raise ValueError("invalid parameter set types")
    if end != len(config):
        if len(config) - end < 4 or tuple(config[end:end + 3]) != (0xFD, 0xF8, 0xF8):
            raise ValueError("unexpected High-profile chroma or bit depth")
        extensions, end = nals(config, end + 4, 2, config[end + 3])
        if end != len(config) or any(n[0] & 31 != 13 for n in extensions):
            raise ValueError("invalid sequence parameter set extensions")
        sps += extensions
    return length_size, sps + pps


def packet_table(command, config):
    report = subprocess.check_output(command + ["-f", "framehash", "-"], text=True)
    header = re.search(r"^#extradata 0,\s*(\d+),\s*([0-9a-f]{64})$", report, re.M)
    clock = re.search(r"^#tb 0: (\d+)/(\d+)$", report, re.M)
    if (not header or int(header[1]) != len(config) or header[2] != sha256(config).hexdigest()
            or not clock or "#codec_id 0: h264" not in report or "#dimensions 0: 3840x2160" not in report):
        raise ValueError("FFmpeg and the Sony container configuration differ")
    records = []
    for line in report.splitlines():
        if not line or line.startswith("#"):
            continue
        stream, dts, pts, duration, size, digest = map(str.strip, line.split(","))
        if stream != "0" or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("unexpected packet digest record")
        records.append(dict(dts=int(dts), pts=int(pts), duration=int(duration), avcc_bytes=int(size), avcc_sha256=digest))
    if not records or any(a["dts"] >= b["dts"] for a, b in zip(records, records[1:])):
        raise ValueError("missing or out-of-order source DTS")
    if len({row["pts"] for row in records}) != len(records) or any(row["duration"] <= 0 for row in records):
        raise ValueError("invalid source presentation timeline")
    return [int(clock[1]), int(clock[2])], records


def write_access_units(access_units, command, records, field_bytes, parameters):
    count = Counter()
    start = 0
    with access_units.open("xb") as output, subprocess.Popen(command + ["-f", "data", "-"], stdout=subprocess.PIPE) as process:
        try:
            for row in records:
                packet = process.stdout.read(row["avcc_bytes"])
                if len(packet) != row["avcc_bytes"] or sha256(packet).hexdigest() != row["avcc_sha256"]:
                    raise ValueError("copy data differs from the original packet")
                source_nals, end = nals(packet, 0, field_bytes)
                types = [nal[0] & 31 for nal in source_nals]
                idr = 5 in types
                if end != len(packet) or not any(kind in (1, 5) for kind in types):
                    raise ValueError("packet is missing a complete coded slice")
                count.update(types)
                after_aud = int(types[0] == 9)
                copies = parameters if idr else []
                payloads = source_nals[:after_aud] + copies + source_nals[after_aud:]
                au = b"".join(START + nal for nal in payloads)
                output.write(au)
                row.update(annexb_offset=start, annexb_bytes=len(au), annexb_sha256=sha256(au).hexdigest(),
                           source_nal_types=types, source_nal_bytes=[len(nal) for nal in source_nals],
                           idr=idr, config_copy_index=after_aud if copies else None)
                start += len(au)
            if process.stdout.read(1) or process.wait():
                raise ValueError("FFmpeg video data did not end at the last verified packet")
        except BaseException:
            process.kill()
            raise
    with access_units.open("rb") as packed:
        for row in records:
            if packed.tell() != row["annexb_offset"]:
                raise ValueError("packaged access unit offset changed")
            lengths = row["source_nal_bytes"].copy()
            insertion = row["config_copy_index"]
            if insertion is not None:
                lengths[insertion:insertion] = list(map(len, parameters))
            restored = bytearray()
            for index, size in enumerate(lengths):
                if packed.read(4) != START:
                    raise ValueError("invalid packaged start code")
                payload = packed.read(size)
                if insertion is not None and insertion <= index < insertion + len(parameters):
                    if payload != parameters[index - insertion]:
                        raise ValueError("copied parameter set changed")
                else:
                    restored.extend(size.to_bytes(field_bytes, "big"))
                    restored.extend(payload)
            if sha256(restored).hexdigest() != row["avcc_sha256"]:
                raise ValueError("stored access unit cannot recover the source packet")
        if packed.read(1):
            raise ValueError("unexpected data after the last packaged access unit")
    return count, start


def prepare(source, destination, ffmpeg):
    with source.open("rb") as original:
        media_hash = file_digest(original, "sha256").hexdigest()
    if media_hash != SONY_SHA256:
        raise ValueError("source differs from the pinned Sony camera clip")
    config = container_config(source)
    field_bytes, parameters = config_nals(config)
    command = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-copyts", "-i", str(source),
               "-map", "0:v:0", "-c:v", "copy", "-avoid_negative_ts", "disabled"]
    clock, records = packet_table(command, config)
    display_order = sorted(range(len(records)), key=lambda index: records[index]["pts"])
    for rank, index in enumerate(display_order):
        records[index]["display_index"] = rank
    first_timestamp = min(min(row["pts"], row["dts"]) for row in records)
    timestamp_offset = max(0, -first_timestamp)
    destination.mkdir(mode=0o700)
    with TemporaryDirectory(dir=destination) as scratch:
        access_units = Path(scratch) / "access_units.h264"
        count, size = write_access_units(access_units, command, records, field_bytes, parameters)
        receipt = {
            "source_sha256": media_hash,
            "source_resolution": [3840, 2160],
            "time_base": clock,
            "unsigned_board_timestamp_offset_ticks": timestamp_offset,
            "source_packet_count": len(records),
            "display_order_reorders": display_order != list(range(len(records))),
            "source_nal_counts": dict(count),
            "avcc_length_bytes": field_bytes,
            "avcc_sha256": sha256(config).hexdigest(),
            "parameter_set_types": [nal[0] & 31 for nal in parameters],
            "payload_filename": access_units.name,
            "annexb_bytes": size,
            "packets": records,
        }
        manifest = Path(scratch) / "packet_manifest.json"
        manifest.write_text(json.dumps(receipt, indent=2) + "\n")
        access_units.rename(destination / access_units.name)
        manifest.rename(destination / manifest.name)
    print(f"Verified {len(records)} unchanged access units in {destination / 'packet_manifest.json'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    try:
        prepare(args.source, args.destination, args.ffmpeg)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
