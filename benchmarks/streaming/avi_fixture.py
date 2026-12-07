"""Write a minimal progressive video AVI fixture with caller-provided coded packets."""

import struct


def chunk(kind, data):
    return kind + struct.pack("<I", len(data)) + data + (b"\x00" if len(data) % 2 else b"")


def avi(path, packets, width, height, codec_tag, extra, fps=30):
    size = max(map(len, packets))
    file_header = struct.pack("<14I", 1_000_000 // fps, size * fps, 0, 0, len(packets), 0,
                              1, size, width, height, 0, 0, 0, 0)
    stream_header = struct.pack("<4s4sIHH8I4h", b"vids", codec_tag, 0, 0, 0, 0, 1, fps, 0,
                                len(packets), size, 0xffffffff, 0, 0, 0, width, height)
    format_header = struct.pack("<IiiHH4sIiiII", 40 + len(extra), width, height, 1, 16, codec_tag,
                                width * height * 2, 0, 0, 0, 0) + extra
    info = chunk(b"LIST", b"strl" + chunk(b"strh", stream_header) + chunk(b"strf", format_header))
    header = chunk(b"LIST", b"hdrl" + chunk(b"avih", file_header) + info)
    media = chunk(b"LIST", b"movi" + b"".join(chunk(b"00dc", packet) for packet in packets))
    path.write_bytes(chunk(b"RIFF", b"AVI " + header + media))
