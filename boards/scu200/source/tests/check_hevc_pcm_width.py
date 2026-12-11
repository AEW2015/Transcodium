#!/usr/bin/env python3
"""Verify repacked PCM with FFmpeg libav and libde265 against the 1080p oracle."""
import argparse
import ctypes as ct
import hashlib
import json
import math
import subprocess
from pathlib import Path

AU_BYTES = 3_149_855
FRAME_BYTES = 3_110_400
ORDERS = ((0, 1, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0))


def decode_de265(path, payload, visible_width=1920, visible_height=1080):
    library = ct.CDLL(str(path.resolve()))
    context = ct.c_void_p
    signatures = {
        "new_decoder": (context, ()),
        "free_decoder": (ct.c_int, (context,)),
        "push_data": (ct.c_int, (context, ct.c_char_p, ct.c_int, ct.c_int64, context)),
        "flush_data": (ct.c_int, (context,)),
        "decode": (ct.c_int, (context, ct.POINTER(ct.c_int))),
        "get_next_picture": (context, (context,)),
        "get_image_width": (ct.c_int, (context, ct.c_int)),
        "get_image_height": (ct.c_int, (context, ct.c_int)),
        "get_image_plane": (context, (context, ct.c_int, ct.POINTER(ct.c_int))),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(library, "de265_" + name)
        function.restype = result
        function.argtypes = arguments

    decoder = library.de265_new_decoder()
    if not decoder:
        raise RuntimeError("Could not allocate libde265 decoder")
    raw = bytearray()
    chroma = (visible_width // 2, visible_height // 2)
    shapes = ((visible_width, visible_height), chroma, chroma)
    try:
        if library.de265_push_data(decoder, payload, len(payload), 0, None):
            raise RuntimeError("libde265 rejected input")
        if library.de265_flush_data(decoder):
            raise RuntimeError("libde265 rejected flush")
        more = ct.c_int(1)
        while more.value:
            status = library.de265_decode(decoder, ct.byref(more))
            if status:
                raise RuntimeError(f"libde265 decode status {status}")
            while picture := library.de265_get_next_picture(decoder):
                for plane, shape in enumerate(shapes):
                    width = library.de265_get_image_width(picture, plane)
                    height = library.de265_get_image_height(picture, plane)
                    if (width, height) != shape:
                        raise RuntimeError(f"Unexpected libde265 geometry {width}x{height}")
                    stride = ct.c_int()
                    base = library.de265_get_image_plane(picture, plane, ct.byref(stride))
                    for row in range(height):
                        raw.extend(ct.string_at(base + row * stride.value, width))
    finally:
        library.de265_free_decoder(decoder)
    return raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("de265_library", type=Path)
    parser.add_argument("box_reference", type=Path)
    parser.add_argument("lanczos_reference", type=Path)
    args = parser.parse_args()
    box = args.box_reference.read_bytes()
    with args.lanczos_reference.open("rb") as source:
        lanczos = source.read(3 * FRAME_BYTES)
    if len(box) != 3 * FRAME_BYTES or len(lanczos) != len(box):
        raise SystemExit("Wrong reference size")

    results = []
    for stream, order in enumerate(ORDERS):
        annexb = args.work / f"stream-{stream}.hevc"
        pixels = args.work / f"stream-{stream}.i420"
        subprocess.run([
            "gst-launch-1.0", "-q", "filesrc", f"location={annexb}", f"blocksize={AU_BYTES}", "!",
            "video/x-h265,stream-format=byte-stream,alignment=au", "!", "avdec_h265", "!",
            "video/x-raw,format=I420,width=1920,height=1080", "!", "filesink", f"location={pixels}",
        ], check=True)
        expected = b"".join(box[i * FRAME_BYTES:(i + 1) * FRAME_BYTES] for i in order)
        actual = pixels.read_bytes()
        if actual != expected or decode_de265(args.de265_library, annexb.read_bytes()) != expected:
            raise SystemExit(f"Stream {stream} decode differs from ordered 1080p reference")
        target = b"".join(lanczos[i * FRAME_BYTES:(i + 1) * FRAME_BYTES] for i in order)
        squared_error = sum((a - b) ** 2 for a, b in zip(actual, target, strict=True))
        results.append({"stream": stream, "order": order, "exact_samples_per_decoder": len(actual),
                        "raw_sha256": hashlib.sha256(actual).hexdigest(),
                        "lanczos_all_plane_psnr_db": 10 * math.log10(255**2 * len(actual) / squared_error)})
    report = json.dumps(results, indent=2) + "\n"
    (args.work / "decode-results.json").write_text(report)
    print(report, end="")


if __name__ == "__main__":
    main()
