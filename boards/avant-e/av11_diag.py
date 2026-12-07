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
    if flags != ONLINE or len(payload) != 40 or payload[:4] != b"AVD1":
        raise RuntimeError(f"Invalid AV11 diagnostic reply ({flags:#x}, {len(payload)} bytes)")
    count, crc, status, geometry = struct.unpack_from("<IIII", payload, 4)
    return {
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--serial", default="000000000001")
    parser.add_argument("--count", type=int)
    parser.add_argument("--chunk", type=int, default=PRORES_CHUNK)
    args = parser.parse_args()
    if not 1 <= args.chunk <= PRORES_CHUNK or (args.count is not None and args.count < 1):
        parser.error("invalid chunk or picture count")
    pictures = list(load_fixture(args.fixture, "prores_av1_stream"))[:args.count]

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
            result.update(index=index, input_bytes=len(source), input_crc32=f"{zlib.crc32(source):08x}",
                          input_prefix=source[:8].hex())
            print(json.dumps(result), flush=True)
            if "error" in result:
                mailbox.reset()
    finally:
        session.close()


if __name__ == "__main__":
    main()
