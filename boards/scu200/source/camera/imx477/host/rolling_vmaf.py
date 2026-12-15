"""Score windows of matched, full-resolution YUV frames off the capture path."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

WIDTH = 1920
HEIGHT = 1080
WINDOW_FRAMES = 8
YUV420_BYTES = WIDTH * HEIGHT * 3 // 2


def find_vmaf():
    local = Path(__file__).resolve().parents[3] / "work/av1-encode-sim/vmaf"
    binary = shutil.which("vmaf") or (str(local) if local.is_file() else None)
    if binary is None:
        raise FileNotFoundError("Install vmaf on PATH or disable VMAF for live preview")
    return binary


def window_report(binary, pairs, *, planar_input=False, threads=2):
    with TemporaryDirectory(prefix="scu200-vmaf-") as scratch:
        scratch = Path(scratch)
        ref = scratch / "reference.yuv"
        av1 = scratch / "decoded.yuv"
        result = scratch / "vmaf.json"
        with ref.open("wb") as reference, av1.open("wb") as distorted:
            for raw, decoded in pairs:
                if planar_input:
                    reference.write(raw)
                else:
                    yuyv = np.frombuffer(raw, np.uint8).reshape(HEIGHT, WIDTH // 2, 4)
                    reference.write(yuyv[:, :, ::2].tobytes())
                    for channel in (1, 3):
                        chroma = yuyv[::2, :, channel].astype(np.uint16) + yuyv[1::2, :, channel]
                        reference.write(((chroma + 1) >> 1).astype(np.uint8).tobytes())
                distorted.write(decoded)
        subprocess.run([
            binary, "-q", "-r", str(ref), "-d", str(av1), "-w", str(WIDTH),
            "-h", str(HEIGHT), "-p", "420", "-b", "8", "--threads", str(threads), "--json",
            "--model", "version=vmaf_v0.6.1", "-o", str(result),
        ], capture_output=True, check=True, timeout=20)
        report = json.loads(result.read_text())
        if len(report["frames"]) != len(pairs):
            raise RuntimeError("VMAF analyzed an incomplete frame window")
        return report


def score_window(binary, pairs, *, planar_input=False):
    report = window_report(binary, pairs, planar_input=planar_input)
    return round(report["pooled_metrics"]["vmaf"]["mean"], 2)
