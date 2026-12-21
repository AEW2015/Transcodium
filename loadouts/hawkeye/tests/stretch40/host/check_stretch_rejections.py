#!/usr/bin/env python3
"""Exercise capture corruption and protocol mixing against a complete held-out replay."""

import argparse
import json
from pathlib import Path
import shutil
from struct import pack
from tempfile import TemporaryDirectory

from paced_two_slot_trace import convert
from paced_payload import HEADER, PICTURE


def rejected(bundle, output, capture, message, **options):
    try:
        convert(bundle, capture, output, "mock", **options)
    except ValueError as error:
        assert message in str(error), (message, str(error))
    else:
        raise AssertionError(f"accepted {message}")
    assert not output.exists()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="held-out approved ProRes fixture bundle")
    parser.add_argument("capture", type=Path, help="known-good 40 Hz capture")
    parser.add_argument("trace", type=Path, help="JSONL trace from that same capture")
    parser.add_argument("control", type=Path, help="32 Hz capture used to check format rejection")
    args = parser.parse_args()
    with args.trace.open() as stream:
        header, row0, row1, row2 = (json.loads(next(stream)) for _ in range(4))
    first = HEADER.size
    stride0 = PICTURE.size + 8 + row0["output_bytes"]
    stride1 = PICTURE.size + 8 + row1["output_bytes"]
    second = first + stride0
    third = second + stride1
    assert row0["host_complete_ns"] < row2["upload_started_ns"] < row1["host_complete_ns"]
    mutations = (
        (0, b"HWPTR001", "fixed-profile 40 fps capture header"),
        (8, pack("<I", 19_200), "fixed-profile 40 fps capture header"),
        (24, pack("<Q", header["start_ns"]), "invalid drain boundary"),
        (first, pack("<I", 1), "incorrect capture tag"),
        (first + 4, pack("<I", row0["output_bytes"] + 1), "incorrect capture tag or extent"),
        (first + 40, pack("<Q", header["start_ns"] - 1), "invalid duplex stage boundaries"),
        (second + 40, pack("<Q", row1["uploaded_ns"] + 1), "invalid duplex stage boundaries"),
        (first + 32, pack("<Q", row2["upload_started_ns"] + 1), "invalid duplex stage boundaries at picture 2"),
        (third + 48, b"\x00", "captured AV1 differs"),
    )
    with TemporaryDirectory(prefix="hawkeye-stretch-rejections-") as tmp:
        temp = Path(tmp)
        bad = temp / "bad.bin"
        output = temp / "bad-trace"
        shutil.copyfile(args.capture, bad)
        for offset, changed, message in mutations:
            with bad.open("r+b") as stream:
                stream.seek(offset)
                before = stream.read(len(changed))
                if before == changed:
                    changed = bytes(value ^ 1 for value in changed)
                stream.seek(offset)
                stream.write(changed)
            rejected(args.bundle, output, bad, message, fps=40)
            with bad.open("r+b") as stream:
                stream.seek(offset)
                stream.write(before)
        with bad.open("ab") as stream:
            stream.write(b"\0")
        rejected(args.bundle, output, bad, "fixed-profile 40 fps capture extent", fps=40)
        with bad.open("r+b") as stream:
            stream.truncate(args.capture.stat().st_size - 1)
        rejected(args.bundle, output, bad, "fixed-profile 40 fps capture extent", fps=40)
        rejected(args.bundle, output, args.capture, "invalid paced capture header", fps=32)
        rejected(args.bundle, output, args.control, "fixed-profile 40 fps capture extent", fps=40)
        rejected(args.bundle, output, args.capture, "no installed-module and farm receipt binding", fps=40, farm_log=bad)
        print(f"PASS {len(mutations) + 5} negative cases")


if __name__ == "__main__":
    main()
