#!/usr/bin/env python3
"""Score exact P4 output using the independently scaled q116 reference."""

from argparse import ArgumentParser
from fractions import Fraction
import json
from pathlib import Path
from runpy import run_path
from shutil import which
from tempfile import TemporaryDirectory


STRIPE = Path(__file__).resolve().parents[3] / "transcoder/av1/mode/stripe_quality"


def score(source, capture, model_path, ffmpeg):
    helper = run_path(str(STRIPE / "compare_camera_end_to_end.py"))
    digest, raw_file, picture_log = (helper[name] for name in ("digest", "raw_file", "picture_log"))
    canonical = run_path(str(helper["SCORER"]))["measure"]
    scale, raw_output = helper["SCALE"], helper["RAW_OUTPUT"]
    model = json.loads(model_path.read_text())
    control = json.loads((STRIPE / "p1-q116-blackmagic-end-to-end-quality.json").read_text())
    count, decoders = model["frames"], model["stock_decoder_i420_sha256"]
    if (model["route"] != "p4" or model["physical_hardware"] or
            count != model["distinct_source_pictures"] or count != control["frames"] or
            digest(source) != model["source_clip_sha256"] or model["source_clip_sha256"] != control["source_sha256"] or
            digest(capture) != model["capture_sha256"] or digest(ffmpeg) != control["ffmpeg_sha256"] or
            scale != control["reference_filter"] or model["source_fps"] != control["presentation_fps"] or
            model["source_time_base"] != control["source_time_base"] or
            set(decoders) != {"ffmpeg", "libde265"} or decoders["ffmpeg"] != decoders["libde265"]):
        raise ValueError("the P4 source, model or q116 reference differs")
    fps = Fraction(model["source_fps"])
    base = [ffmpeg, "-nostdin", "-hide_banner", "-xerror", "-v", "info", "-threads", "1"]
    with TemporaryDirectory(prefix="hawkeye-p4-lanczos-") as scratch:
        reference, decoded = (Path(scratch) / f"{name}.i420" for name in ("reference", "decoded"))
        source_rows = picture_log(raw_file([*base, "-i", source, "-vf", "showinfo," + scale, *raw_output], reference))
        if ([int(row[1]) for row in source_rows] != [row[0] for row in model["source_timestamps"]] or
                digest(reference) != control["reference_i420_sha256"]):
            raise ValueError("the Lanczos reference or original display timestamps differ")
        rows = picture_log(raw_file([*base, "-f", "hevc", "-i", capture, "-vf", "showinfo", *raw_output], decoded))
        if len(rows) != count or any((row[2], row[3]) != ("1920", "1080") for row in rows):
            raise ValueError("the HEVC replay does not contain every visible 1080p picture")
        metric = canonical(str(ffmpeg), "1080p", fps, decoded, reference, capture.stat().st_size)
    if metric["decoded_sha256"] != decoders["ffmpeg"]:
        raise ValueError("the scored output differs from the independently verified decoder hashes")
    metric.pop("frame_metrics")
    return {"scope": "Full Blackmagic P4 HEVC RTL replay against independent Lanczos",
            "physical_hardware": False, "base_id": model["base_id"], "source_sha256": model["source_clip_sha256"],
            "capture_sha256": model["capture_sha256"], "model_receipt_sha256": digest(model_path),
            "stock_decoder_i420_sha256": decoders, "reference_filter": scale, **metric}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("source", "capture", "model_receipt", "receipt"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    executable = which(args.ffmpeg)
    if executable is None:
        parser.error("FFmpeg with libvmaf is required")
    result = score(args.source, args.capture, args.model_receipt, Path(executable).resolve())
    with args.receipt.open("x") as stream:
        stream.write(json.dumps(result, indent=2) + "\n")
    print(args.receipt)
