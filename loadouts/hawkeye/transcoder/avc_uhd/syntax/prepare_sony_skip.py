#!/usr/bin/env python3
"""Join stock FFmpeg macroblock types to the verified Sony CABAC slice starts."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import subprocess


H264_LOG = re.compile(r"^\[h264 @ [^\]]+\] (.*)$")
SHOWINFO = re.compile(r"^\[Parsed_showinfo_\d+ @ [^\]]+\] n:\s*\d+\s+pts:\s*(-?\d+).*\btype:([IPB])\b")
START = b"\x00\x00\x00\x01"
EPB = re.compile(rb"\x00\x00\x03(?=[\x00-\x03])")
MB_SYMBOLS = set("PAiIdDgGS><X")
SKIP_SYMBOLS = set("dgS")
SLICE_TYPES = ("P", "B", "I")


def headers_by_packet(fixture, manifest, ingress):
    data = (ingress / "result.json").read_text()
    receipt = json.loads(data)
    if receipt["source_sha256"] != manifest["source_sha256"] or receipt["result"] != "PASS":
        raise ValueError("ingress result does not verify the prepared Sony clip")
    slices = []
    for line in (ingress / "sony.log").read_text().splitlines():
        label, *fields = line.split()
        if label == "H":
            values = list(map(int, fields))
            if values[0] != 0:
                raise ValueError("ingress log contains an error event")
            if values[1] in (1, 5):
                slices.append(values)
    if len(slices) != receipt["verified_cabac_slice_count"]:
        raise ValueError("ingress log has the wrong count of slice headers")
    headers = iter(slices)
    packets = []
    with (fixture / manifest["payload_filename"]).open("rb") as media:
        for record in manifest["packets"]:
            packet = media.read(record["annexb_bytes"])
            if sha256(packet).hexdigest() != record["annexb_sha256"]:
                raise ValueError("prepared access unit hash changed")
            current = []
            for nal in packet.split(START)[1:]:
                if (nal[0] & 31) in (1, 5):
                    row = next(headers, None)
                    if row is None or row[1:3] != [nal[0] & 31, (nal[0] >> 5) & 3]:
                        raise ValueError("prepared NALs do not align with ingress observations")
                    # Up to 64 EBSP bytes cover the slice header and the first eight CABAC bytes.
                    rbsp = EPB.sub(b"\x00\x00", nal[1:65])
                    start = row[-1]
                    cabac = rbsp[start:start + 8]
                    if len(cabac) != 8:
                        raise ValueError("short CABAC slice data")
                    current.append((row[3], row[4], row[10], row[11], cabac))
            if not current:
                raise ValueError("access unit lacks slice headers")
            packets.append(current)
        if media.read(1) or next(headers, None) is not None:
            raise ValueError("unexpected trailing bytes or slice headers")
    return packets


def read_stock_types(log, width, height, addresses, with_qp=False, with_partition=False):
    frames = {}
    targets = {divmod(address, width): address for address in addresses}
    current_type = None
    symbols = {}
    row = 0
    chars = 5 if with_qp else 3
    symbol_at = 2 if with_qp else 0
    for line in log:
        if found := H264_LOG.match(line):
            message = found[1]
            if message.startswith("New frame, type: "):
                if current_type is not None:
                    raise ValueError("stock decoder began a new macroblock map before a PTS was attached")
                current_type = message[-1]
                symbols = {}
                row = 0
            elif current_type is not None and row < height:
                if len(message) != width * chars or any(c not in MB_SYMBOLS for c in message[symbol_at::chars]):
                    raise ValueError(f"unexpected stock macroblock row {row}")
                for (target_row, column), address in targets.items():
                    if row == target_row:
                        start = column * chars
                        symbol = message[start + symbol_at]
                        if with_qp or with_partition:
                            details = [symbol]
                            if with_qp:
                                details.append(int(message[start:start + 2]))
                            if with_partition:
                                details.append(message[start + symbol_at + 1])
                            symbols[address] = tuple(details)
                        else:
                            symbols[address] = symbol
                row += 1
        elif found := SHOWINFO.match(line):
            pts, picture_type = int(found[1]), found[2]
            if pts in frames or picture_type != current_type or row != height or len(symbols) != len(addresses):
                raise ValueError(f"stock macroblock map does not match displayed picture at PTS {pts}")
            frames[pts] = (picture_type, symbols)
            current_type = None
    if current_type is not None:
        raise ValueError("stock decoder did not attach a timestamp to its last macroblock map")
    return frames


def stock_types(ffmpeg, source, log, width, height, addresses):
    args = [ffmpeg, "-nostats", "-nostdin", "-hide_banner", "-loglevel", "repeat+debug", "-xerror", "-copyts",
            "-c:v", "h264", "-threads", "1", "-debug", "mb_type", "-i", str(source), "-map", "0:v:0",
            "-vf", "showinfo=checksum=0", "-fps_mode", "passthrough", "-f", "null", "-"]
    with log.open("w") as output:
        subprocess.run(args, stdout=subprocess.DEVNULL, stderr=output, check=True)
    with log.open() as stock_log:
        return read_stock_types(stock_log, width, height, addresses)


def prepare(source, fixture, ingress, output, ffmpeg):
    manifest = json.loads((fixture / "packet_manifest.json").read_text())
    with source.open("rb") as original:
        if file_digest(original, "sha256").hexdigest() != manifest["source_sha256"]:
            raise ValueError("Sony MP4 differs from the source of the ingress fixture")
    packets = headers_by_packet(fixture, manifest, ingress)
    width, height = (samples // 16 for samples in manifest["source_resolution"])
    addresses = {fields[0] for packet in packets for fields in packet}
    output.mkdir(mode=0o700)
    frames = stock_types(ffmpeg, source, output / "ffmpeg-mb.log", width, height, addresses)
    if set(frames) != {record["pts"] for record in manifest["packets"]}:
        raise ValueError("stock decode has missing or unexpected presentation timestamps")
    summary = Counter()
    with (output / "vectors.txt").open("w") as vectors:
        for index, (record, packet) in enumerate(zip(manifest["packets"], packets, strict=True)):
            frame_type, symbols = frames[record["pts"]]
            for address, slice_type, slice_qpy, cabac_init_idc, data in packet:
                kind = SLICE_TYPES[slice_type % 5]
                if kind != frame_type:
                    raise ValueError(f"source slice type differs from stock picture type at AU {index}")
                if kind == "I":
                    continue
                skipped = int(symbols[address] in SKIP_SYMBOLS)
                initial_offset = (data[0] << 1) | (data[1] >> 7)
                summary[kind, "skipped" if skipped else "coded"] += 1
                print(index, address, slice_type, slice_qpy, cabac_init_idc, initial_offset, skipped, data.hex(),
                      file=vectors)
    receipt = {
        "source_sha256": manifest["source_sha256"], "stock_pictures_pts_matched": len(frames),
        "first_macroblock_addresses": sorted(addresses), "vectors": sum(summary.values()),
        "stock_classification": {f"{kind}_{label}": count for (kind, label), count in sorted(summary.items())},
    }
    (output / "stock-skip-result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="the original Sony A7C MP4")
    parser.add_argument("fixture", type=Path, help="directory from prepare_native_avc.py")
    parser.add_argument("ingress", type=Path, help="passing directory from verify_ingress.py")
    parser.add_argument("output", type=Path, help="new private directory for decoder logs and vectors")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    try:
        prepare(args.source, args.fixture, args.ingress, args.output, args.ffmpeg)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
