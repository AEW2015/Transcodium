"""Compare full RAW12 pattern RTL output to the camera model and libaom."""
import argparse
from pathlib import Path
from runpy import run_path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PORTS = HERE.parents[2]
sys.path[:0] = [str(PORTS / "fixtures"), str(PORTS / "su65/quality90/model"), str(HERE.parent/"host")]
from check import FFMPEG, RAW, file_hash, sha, validate_ivf
from oracle import q, transform
from pack import frame_header

compare = run_path(str(PORTS / "pattern/check.py"))["compare"]


def verify(frames, phase, replay):
    kind = 'replay' if replay else 'pattern'
    movie = Path(kind + '.ivf')
    work = Path.cwd()
    # Generate the exact same moving 32x32 patch as imx477_pattern. The
    # independent encoder accepts visible I420 and restores neutral padding.
    raw = Path("rtl.i420")
    if raw.stat().st_size != RAW * frames:
        raise ValueError("Wrong raw source length")
    if not replay:
        with raw.open("rb") as source:
            for i in range(frames):
                compare(source.read(RAW), (phase + i) % 60)
    q.HOST["crop_i420"](raw, Path("visible.i420"), 1920, 1080,
                        1920, 1088, frames)
    # quality90 model with 28 retained luma coefficients and every frame intra.
    q.build(work, lambda src: transform(src, 28, 1, 0, 1, 0, period=1))
    with open("oracle.log", "w") as log:
        subprocess.run([work/"sweep", "80", "--fixed-tile", work, "visible.i420",
                        "1088", str(frames)], check=True, stdout=log)
    tiles = [Path(f"frame-{i}.tile") for i in range(frames)]
    for i, path in enumerate(tiles):
        expected = Path(f"tile-{i}-0.bin").read_bytes()
        actual = path.read_bytes()
        if actual != expected:
            pos = next((n for n, (a, b) in enumerate(zip(actual, expected)) if a != b),
                       min(len(actual), len(expected)))
            raise ValueError(f"Frame {i} differs at byte {pos}, RTL {len(actual)}, model {len(expected)}")
    subprocess.run([sys.executable, "-B", HERE.parent/"host/pack.py", movie, *tiles],
                   check=True)
    sizes = [len(frame_header(i, n)) - 12 + n
             for i, n in enumerate(path.stat().st_size for path in tiles)]
    report = validate_ivf(movie, 1920, 1088, range(frames), sizes, 30, FFMPEG)
    recon = Path("tile-recon.i420")
    with recon.open("rb") as pixels:
        for i, digest in enumerate(report["picture_sha256"]):
            if digest != sha(pixels.read(RAW)):
                raise ValueError(f"Frame {i} differs after dav1d decode")
        if pixels.read(1):
            raise ValueError("Trailing reference pixels")
    print(f"STREAM_{kind.upper()}_PASS frames={frames} decoded_sha256={file_hash(recon)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frames", type=int)
    parser.add_argument("--phase", type=int, default=0)
    parser.add_argument("--replay", action="store_true")
    verify(**vars(parser.parse_args()))
