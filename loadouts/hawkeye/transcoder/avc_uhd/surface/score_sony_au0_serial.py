#!/usr/bin/env python3
"""Score both live Sony AU0 RTL outputs against the original presentation picture."""

from argparse import ArgumentParser
from fractions import Fraction
import json
from pathlib import Path
from runpy import run_path
import subprocess
from tempfile import TemporaryDirectory


SURFACE = Path(__file__).resolve().parent
SCORER = SURFACE.parents[2] / "tests/score_output_quality.py"
FPS = Fraction(30000, 1001)
REFERENCE_FILTER = (
    "scale=1920:1080:flags=lanczos+accurate_rnd:in_range=tv:out_range=tv:"
    "in_color_matrix=bt709:out_color_matrix=bt709,format=yuv420p"
)


def measure(ffmpeg, source, av1, hevc):
    scoring = run_path(str(SCORER))
    digest = scoring["sha256"]
    source_receipt = json.loads((SURFACE.parent / "ingress/result.json").read_bytes())
    decode_path = SURFACE / "au0_serial_picture/sony-au0-serial-picture-live.json"
    av1_path = SURFACE / "au0_serial_av1/sony-au0-serial-av1-live.json"
    hevc_path = SURFACE / "au0_serial_hevc/sony-au0-serial-hevc-live.json"
    decode, av1_proof, hevc_proof = [json.loads(path.read_bytes()) for path in (decode_path, av1_path, hevc_path)]
    av1_encoded, hevc_encoded = av1_proof["encode"], hevc_proof["encode"]
    if (digest(source) != source_receipt["source_sha256"] or
            digest(av1) != av1_encoded["obu_sha256"] or digest(hevc) != hevc_encoded["bitstream_sha256"] or
            any(proof["physical"] for proof in (decode, av1_proof, hevc_proof)) or
            any(proof["input_annexb_sha256"] != decode["input_annexb_sha256"] or
                proof["encoded_access_units"] != 1 for proof in (av1_proof, hevc_proof)) or
            av1_proof["scale"]["nv12_sha256"] != hevc_proof["scale"]["nv12_sha256"]):
        raise ValueError("the original clip and both captures must match the live serial RTL receipts")

    command = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-threads", "1"]
    pts = decode["native_pts"]
    with TemporaryDirectory(prefix="sony-au0-quality-") as directory:
        work = Path(directory)
        original = work / "original.i420"
        reference = work / "lanczos.i420"
        subprocess.run([*command, "-copyts", "-i", source, "-map", "0:v:0", "-filter_threads", "1",
                        "-vf", f"select=eq(pts\\,{pts}),format=yuv420p", "-fps_mode", "passthrough",
                        "-frames:v", "1", "-threads", "1", "-f", "rawvideo", original], check=True)
        if original.stat().st_size != 3840 * 2160 * 3 // 2 or digest(original) != decode["stock_i420_sha256"]:
            raise ValueError("stock decoding did not select the original picture reconstructed by RTL")
        subprocess.run([*command, "-f", "rawvideo", "-video_size", "3840x2160", "-pixel_format", "yuv420p",
                        "-framerate", str(FPS), "-i", original, "-filter_threads", "1", "-vf", REFERENCE_FILTER,
                        "-frames:v", "1", "-threads", "1", "-f", "rawvideo", reference], check=True)
        if reference.stat().st_size != 1920 * 1080 * 3 // 2:
            raise ValueError("the independent Lanczos reference must contain one complete 1080p picture")
        routes = {}
        for name, capture, proof_path, stock_decodes, container, decoder in (
            ("av1", av1, av1_path, av1_encoded["stock_decoded_i420_sha256"], "obu", "libdav1d"),
            ("hevc", hevc, hevc_path, hevc_encoded["independent_decoded_i420_sha256"], "hevc", "hevc"),
        ):
            decoded = work / f"{name}.i420"
            subprocess.run([*command, "-f", container, "-c:v", decoder, "-i", capture,
                            "-pix_fmt", "yuv420p", "-threads", "1", "-f", "rawvideo", decoded], check=True)
            if (len(stock_decodes) != 2 or {digest(decoded)} != set(stock_decodes.values()) or
                    decoded.stat().st_size != reference.stat().st_size):
                raise ValueError(f"{name} decoded samples differ from the live replay")
            routes[name] = {"capture_bytes": capture.stat().st_size, "capture_sha256": digest(capture),
                            "live_replay_receipt_sha256": digest(proof_path), "stock_decoder_i420_sha256": stock_decodes,
                            "end_to_end": scoring["measure"](str(ffmpeg), "1080p", FPS, decoded, reference,
                                                             capture.stat().st_size)}
        reference_hash = digest(reference)
    return {"scope": "One original Sony AU0 through modeled RTL decode, FPGA box scaling and separate RTL encoders",
            "physical_hardware": False, "distinct_pictures": 1, "source_clip_sha256": source_receipt["source_sha256"],
            "input_annexb_sha256": decode["input_annexb_sha256"], "presentation_pts": pts, "time_base": "1/30000",
            "fps": str(FPS), "source_decode_receipt_sha256": digest(decode_path),
            "source_decoded_i420_sha256": decode["stock_i420_sha256"],
            "both_rtl_scaler_nv12_sha256": av1_proof["scale"]["nv12_sha256"],
            "reference_filter": REFERENCE_FILTER, "reference_i420_sha256": reference_hash,
            "comparison_sampling": "decoded and reference samples imported as matched raw I420",
            "routes": routes}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("source", "av1", "hevc", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--ffmpeg", required=True, type=lambda path: Path(path).resolve())
    args = parser.parse_args()
    result = measure(args.ffmpeg, args.source, args.av1, args.hevc)
    with args.output.open("x") as stream:
        stream.write(json.dumps(result, indent=2) + "\n")
