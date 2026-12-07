#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Read diagnostic counters before recovering each AV11 error."""

import argparse
import json
from pathlib import Path
import struct
import zlib

from stream_replay import CodecRejected, Mailbox, ONLINE, PRORES_CHUNK, load_fixture


def diagnostics(mailbox):
    flags, payload = mailbox.exchange(profile=True)
    if flags != ONLINE or len(payload) not in (40, 64, 84, 120) or payload[:4] != b"AVD1":
        raise RuntimeError(f"Invalid AV11 diagnostic reply ({flags:#x}, {len(payload)} bytes)")
    count, crc, status, geometry = struct.unpack_from("<IIII", payload, 4)
    report = {
        "decoder_status": status & 15,
        "decoder_error": bool(status & 0x10),
        "video_error": bool(status & 0x20),
        "decoder_status_seen": bool(status & 0x40),
        "picture_committed": bool(status & 0x80),
        "accepted_last": bool(status & 0x100),
        "owned_picture_seen": bool(status & 0x200),
        "width": geometry >> 12,
        "height": geometry & 0xfff,
        "accepted_bytes": count,
        "accepted_crc32": f"{crc:08x}",
        "accepted_prefix": payload[20:20 + min(count, 8)].hex(),
    }


    if len(payload) >= 64:
        fault, position, chroma_v, planes, io, consumed, write_crc, read_crc = struct.unpack_from(
            "<8I", payload, 32
        )
        if fault >> 31:
            report["slice_fault"] = {
                "index": fault & 0xffff,
                "lane": (fault >> 29) & 3,
                "worker_status": (fault >> 27) & 3,
                "mb_x": position & 0x1fff,
                "mb_y": (position >> 13) & 0x1fff,
                "mb_width": (position >> 26) & 15,
                "qscale": chroma_v & 0x3ff,
                "plane_bytes": [planes & 0xffff, planes >> 16, chroma_v >> 16],
                "written_bytes": io & 0xffff,
                "read_requests": io >> 16,
                "entropy_bytes": consumed,
                "write_crc32": f"{write_crc:08x}",
                "entropy_crc32": f"{read_crc:08x}",
            }
            if len(payload) >= 84:
                handoff = int.from_bytes(payload[80:84], "little")
                ram_count, entropy_count = handoff & 15, (handoff >> 4) & 15
                if max(ram_count, entropy_count) > 8:
                    raise RuntimeError("Invalid AV11 byte trace count")
                report["slice_fault"].update(
                    ram_prefix_hex=payload[64:64 + ram_count].hex(),
                    entropy_prefix_hex=payload[72:72 + entropy_count].hex(),
                    ram_to_spill_mask=(handoff >> 8) & 255,
                    entropy_from_spill_mask=(handoff >> 16) & 255,
                )
    if len(payload) >= 120:
        report["stage_fingerprints"] = [f"{word:08x}" for word in struct.unpack_from("<9I", payload, 84)]
    return report


def compare_slice(packet, fault):
    def be(offset, length):
        return int.from_bytes(packet[offset:offset + length], "big")

    picture = 8 + be(8, 2)
    if packet[4:8] != b"icpf" or picture + 8 > len(packet) or packet[picture] >> 3 != 8:
        raise ValueError("Unsupported ProRes trace fixture header")
    width, height = be(16, 2), be(18, 2)
    slice_mb = 1 << ((packet[picture + 7] >> 4) & 3)
    mb_width = (width + 15) // 16
    if (width, height) != (3840, 2160) or mb_width % slice_mb:
        raise ValueError("Unsupported ProRes trace fixture geometry")
    columns = mb_width // slice_mb
    count = columns * ((height + 15) // 16)
    index = fault["index"]
    table = picture + 8
    if index >= count or table + 2 * count > len(packet):
        raise ValueError("Slice index is outside the reference table")
    sizes = [be(table + 2 * entry, 2) for entry in range(index + 1)]
    start = table + 2 * count + sum(sizes[:-1])
    end = start + sizes[-1]
    if not start + 6 <= end <= len(packet) or packet[start] >> 3 not in (6, 8):
        raise ValueError("Invalid reference slice span")
    payload_start = start + (packet[start] >> 3)
    if payload_start >= end:
        raise ValueError("Missing reference slice payload")
    payload = packet[payload_start:end]
    y, u = be(start + 2, 2), be(start + 4, 2)
    qscale = packet[start + 1]
    expected = {
        "mb_x": (index % columns) * slice_mb, "mb_y": index // columns, "mb_width": slice_mb,
        "qscale": (qscale - 96) * 4 if qscale > 128 else qscale,
        "plane_bytes": [y, u, len(payload) - y - u],
    }
    for count_key, crc_key, name in [
        ("written_bytes", "write_crc32", "write"), ("entropy_bytes", "entropy_crc32", "entropy"),
    ]:
        prefix = fault[count_key]
        crc = f"{zlib.crc32(payload[:prefix]):08x}"
        fault[f"{name}_reference_crc32"] = crc
        fault[f"{name}_matches_source"] = prefix <= len(payload) and crc == fault[crc_key]
    fault["descriptor_matches_source"] = all(fault[key] == value for key, value in expected.items())
    for stream in ("ram", "entropy"):
        key = f"{stream}_prefix_hex"
        if key in fault:
            observed = bytes.fromhex(fault[key])
            fault[f"{stream}_expected_prefix_hex"] = payload[:len(observed)].hex()
            fault[f"{stream}_first_differing_byte"] = next(
                (i for i, value in enumerate(observed) if i >= len(payload) or value != payload[i]),
                None,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--serial", default="000000000001")
    parser.add_argument("--count", type=int)
    parser.add_argument("--chunk", type=int, default=PRORES_CHUNK)
    parser.add_argument("--rtl-log", type=Path, help="compare stage fingerprints with the matching RTL replay")
    args = parser.parse_args()
    if not 1 <= args.chunk <= PRORES_CHUNK or (args.count is not None and args.count < 1):
        parser.error("invalid chunk or picture count")
    pictures = list(load_fixture(args.fixture, "prores_av1_stream"))[:args.count]
    reference = None
    if args.rtl_log:
        prefix = "AV11 fingerprints "
        with args.rtl_log.open() as log:
            reference = [line.removeprefix(prefix).split() for line in log if line.startswith(prefix)]
        if len(reference) < len(pictures) or any(len(words) != 9 for words in reference):
            parser.error("RTL log must contain nine stage fingerprints per picture")
        reference = [[f"{int(word, 16):08x}" for word in words] for words in reference]

    from ft601_transport.backend import D3XXBackend
    from ft601_transport.session import Session

    backend = D3XXBackend()
    session = Session(backend, expected_identity=args.serial)
    session.open()
    try:
        mailbox = Mailbox(backend, session.device, b"AV11", args.chunk)
        mailbox.reset()
        for index, (source, expected) in enumerate(pictures):
            try:
                output = mailbox.picture(source)
            except CodecRejected as error:
                result = {"error": str(error)}
            else:
                result = {"output_bytes": len(output), "exact": output == expected}
            result.update(diagnostics(mailbox))
            if reference is not None and "error" not in result:
                board = result.get("stage_fingerprints")
                if board is None:
                    raise RuntimeError("AV11 image does not report stage fingerprints")
                expected = reference[index]
                result["stage_matches_rtl"] = {
                    stage: [actual == golden for actual, golden in zip(board[start:start+3], expected[start:start+3])]
                    for start, stage in [(0, "coefficients"), (3, "reconstructed"), (6, "scaled")]
                }
            if "slice_fault" in result:
                try:
                    compare_slice(source, result["slice_fault"])
                except ValueError as error:
                    result["slice_reference_error"] = str(error)
            result.update(index=index, input_bytes=len(source), input_crc32=f"{zlib.crc32(source):08x}",
                          input_prefix=source[:8].hex())
            print(json.dumps(result), flush=True)
            if "error" in result:
                mailbox.reset()
    finally:
        session.close()


if __name__ == "__main__":
    main()
