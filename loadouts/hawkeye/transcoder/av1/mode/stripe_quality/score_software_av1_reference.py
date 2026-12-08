#!/usr/bin/env python3
"""Measure a pinned all-intra libaom comparison on the same scaler capture."""

from argparse import ArgumentParser
from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace

from run_stripe_quality import software_comparison_capture
from score_captured_stripe import FRAME_BYTES, decoded_digest, digest, score


def run(reference, model_path, output, ffmpeg):
    model = json.loads(model_path.read_text())
    pictures = model["retired_frames"]
    fps = Fraction(model["fps"])
    if (model["gop"] != 1 or pictures != model["distinct_source_pictures"] or pictures <= 0 or
            reference.stat().st_size < pictures * FRAME_BYTES or digest(reference) != model["source_sha256"]):
        raise ValueError("expected the exact distinct input pictures of an all-intra RTL result")
    model_rate = model["achieved_elementary_bits_per_second"]
    if model_rate <= 0:
        raise ValueError("the RTL receipt must record an achieved positive bitrate")

    output.mkdir(mode=0o700)
    args = SimpleNamespace(ffmpeg=ffmpeg, frames=pictures, fps=fps)
    encoded, comparison = software_comparison_capture(args, reference, model_rate, output / "encode", threads=1)

    select = [ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-xerror", "-threads", "1", "-f", "obu",
              "-c:v", "libdav1d", "-i", encoded, "-vf", "showinfo", "-f", "null", "-"]
    with (output / "frame-types.log").open("w") as log:
        subprocess.run(select, stdout=subprocess.DEVNULL, stderr=log, check=True, timeout=180)
    frame_types = re.findall(r"showinfo[^\n]+\bn:\s*(\d+)[^\n]+\biskey:(\d+)\s+type:(\w)",
                             (output / "frame-types.log").read_text())
    if frame_types != [(str(index), "1", "I") for index in range(pictures)]:
        raise ValueError("the software stream does not contain the expected ordered all-intra picture set")

    decoders = {codec: decoded_digest(ffmpeg, codec, encoded, pictures * FRAME_BYTES)
                for codec in ("libdav1d", "libaom-av1")}
    if len(set(decoders.values())) != 1:
        raise ValueError("the software reference decoders disagree")
    quality = score(ffmpeg, encoded, reference, output, pictures, fps)
    report = {"scope": "software AV1 reference on the same captured NV12 used by the RTL stripe model",
              "source_sha256": model["source_sha256"], "rtl_receipt_sha256": digest(model_path),
              "ffmpeg_sha256": digest(ffmpeg), "software_capture": encoded.relative_to(output).as_posix(),
              "fps": str(fps), "gop": 1, "distinct_source_pictures": pictures, "duration_seconds": float(pictures / fps),
              "stock_decoded_i420_sha256": decoders, "rtl_elementary_bits_per_second": model_rate,
              **comparison, **quality}
    receipt = output / "result.json"
    receipt.write_text(json.dumps(report, indent=2) + "\n")
    print(receipt)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("reference", "model_receipt", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", type=lambda value: Path(value).absolute(), required=True)
    args = parser.parse_args()
    run(args.reference, args.model_receipt, args.output, args.ffmpeg)
