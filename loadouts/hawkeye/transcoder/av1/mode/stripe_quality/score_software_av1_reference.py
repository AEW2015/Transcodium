#!/usr/bin/env python3
"""Measure a pinned all-intra libaom comparison on the same scaler capture."""

from argparse import ArgumentParser
from fractions import Fraction
import json
from pathlib import Path
import re
from shutil import copyfile
import subprocess
from types import SimpleNamespace

from run_stripe_quality import software_comparison_capture
from score_captured_stripe import FRAME_BYTES, decoded_digest, digest, score


def checked_preencoded(receipt, encoded, encoded_sha, model, ffmpeg, output):
    if (any(receipt[key] != model[key] for key in ("source_sha256", "fps", "gop", "distinct_source_pictures"))
            or receipt["ffmpeg_sha256"] != digest(ffmpeg) or digest(encoded) != encoded_sha):
        raise ValueError("the preencoded software stream does not match the pinned inputs")
    duration = Fraction(model["distinct_source_pictures"]) / Fraction(model["fps"])
    observed = float(encoded.stat().st_size * 8 / duration)
    target = model["achieved_elementary_bits_per_second"]
    error = (observed - target) / target
    if abs(error) > 0.03:
        raise ValueError(f"the preencoded software stream differs from the measured RTL rate by {error:+.3%}")
    work = output / "encode"
    work.mkdir(mode=0o700)
    target_path = work / encoded.name
    copyfile(encoded, target_path)
    comparison = {"encoder_options": receipt["encoder_options"],
                  "delivered_bits_per_second": observed, "relative_bitrate_error": error,
                  "within_three_percent": True, "encoded_sha256": encoded_sha}
    return target_path, comparison


def archived_first_attempt(archive, encoded_sha, model, ffmpeg, output):
    receipt = json.loads(archive.read_text())
    encoded = archive.parent / "encode/libaom-0.obu"
    target, comparison = checked_preencoded(receipt, encoded, encoded_sha, model, ffmpeg, output)
    return target, {"encoder_options": comparison["encoder_options"],
                    "requested_bits_per_second": round(receipt["rtl_elementary_bits_per_second"]),
                    **comparison, "archive_receipt_sha256": digest(archive), "archive_encode_attempt": 0}


def preencoded_trial(trial, model, ffmpeg, output):
    receipt = json.loads(trial.read_text())
    if receipt["software_capture"] != "trial.obu":
        raise ValueError("expected the original trial.obu next to the preencode receipt")
    encoded = trial.parent / receipt["software_capture"]
    if receipt["capture_bytes"] != encoded.stat().st_size:
        raise ValueError("the preencode receipt does not match the observed capture size")
    target, comparison = checked_preencoded(receipt, encoded, receipt["encoded_sha256"], model, ffmpeg, output)
    return target, {**comparison, "requested_bits_per_second": receipt["requested_bits_per_second"],
                    "trial_receipt_sha256": digest(trial), "trial_command": receipt["command"]}


def run(reference, model_path, output, ffmpeg, *, archive=None, archived_sha=None, trial=None):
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
    if archive is not None:
        encoded, comparison = archived_first_attempt(archive, archived_sha, model, ffmpeg, output)
    elif trial is not None:
        encoded, comparison = preencoded_trial(trial, model, ffmpeg, output)
    else:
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
    reuse = parser.add_mutually_exclusive_group()
    reuse.add_argument("--archive-first-attempt", type=lambda value: Path(value).resolve(),
                       help="receipt from a prior comparison with its original encode/libaom-0.obu")
    reuse.add_argument("--preencoded-trial", type=lambda value: Path(value).resolve(),
                       help="receipt from a one-thread libaom trial with its original trial.obu")
    parser.add_argument("--archived-obu-sha256")
    args = parser.parse_args()
    if bool(args.archive_first_attempt) != bool(args.archived_obu_sha256):
        parser.error("provide both the archive receipt and original AV1 packet digest")
    run(args.reference, args.model_receipt, args.output, args.ffmpeg,
        archive=args.archive_first_attempt, archived_sha=args.archived_obu_sha256, trial=args.preencoded_trial)
