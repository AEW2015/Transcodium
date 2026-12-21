"""Command-line frontend. Structured results go to stdout, progress to stderr."""
import argparse
from dataclasses import asdict, is_dataclass
import json
import sys

from . import __version__, check, encode, HawkEyeError, load, sample, status
from .clips import SAMPLES


def _arguments():
    p = argparse.ArgumentParser(prog="hawkeye", description="HawkEye local PCIe video encoder")
    p.add_argument("--version", action="version", version="%(prog)s "+__version__)
    commands = p.add_subparsers(dest="action", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="write a machine-readable result and hide progress")
    commands.add_parser("status", parents=[common], help="show card and driver readiness")
    commands.add_parser("samples", parents=[common], help="list sample paths")
    inspect = commands.add_parser("check", parents=[common], help="check a sample without opening HawkEye")
    inspect.add_argument("source", nargs="?", default="camera", help="camera, bunny, minute, load or a MOV path")
    inspect.add_argument("--load", action="store_true", help="verify a stitched workload at a custom path")
    transcode = commands.add_parser("encode", parents=[common], help="save a verified 1080p HEVC MP4")
    transcode.add_argument("source", help="camera, bunny, minute or approved MOV path")
    transcode.add_argument("output", help="new MP4 filename")
    test = commands.add_parser("load", parents=[common], help="verify and discard ten-minute workloads")
    test.add_argument("--repeat", type=int, default=1, help="number of passes (1–6)")
    test.add_argument("--source", default="load", help="stitched MOV path")
    return p


def _progress(event):
    print("\r"+str(event).ljust(108), end="", flush=True, file=sys.stderr)


def main(argv=None):
    opts = _arguments().parse_args(argv)
    progress = _progress if not opts.json and sys.stderr.isatty() else None
    code = 0
    try:
        if opts.action == "status":
            result = status()
            message = f"{result.state.upper()}  {result.message}"
            if result.link:
                message += (f"\n{result.address} · {result.link} · {result.completed:,} completed"
                            f" · {result.remaining:,} frames available · {result.opens:,} opens")
            if not result.ready:
                code = 3
        elif opts.action == "samples":
            result = {key: str(sample(key)) for key in (*SAMPLES, "load")}
            message = "\n".join(f"{k:8} {v}" for k, v in result.items())
        elif opts.action == "check":
            try:
                result = check(opts.source, load_only=opts.load, progress=progress)
            finally:
                if progress:
                    print(file=sys.stderr)
            message = (f"Input checked · {result.name} · {result.frames:,} frames · {result.fps:.3f} fps"
                       f" · {result.duration_seconds:.2f}s · {result.audio_tracks} audio tracks")
        else:
            try:
                if opts.action == "load":
                    result = load(opts.repeat, source=opts.source, progress=progress)
                else:
                    result = encode(opts.source, opts.output, progress=progress)
            finally:
                if progress:
                    print(file=sys.stderr)
            target = f"Saved {result.output}" if result.output else "Verified and discarded"
            message = (f"{target} · {result.frames:,} frames · {result.encode_fps:.1f} fps over PCIe"
                       f" · {result.total_seconds:.2f}s total · {result.host_cpu_seconds:.2f} host CPU-s")
    except (KeyboardInterrupt, HawkEyeError) as exc:
        if isinstance(exc, KeyboardInterrupt):
            code, key, message = 130, "interrupted", "Interrupted. Check status before starting another job."
        else:
            code, key, message = (3 if exc.code == "busy" else 1), exc.code, str(exc)
        result = {"error": key, "message": message}
        message = f"{key.upper()}  {message}"
    if opts.json:
        print(json.dumps(asdict(result) if is_dataclass(result) else result, sort_keys=True))
    else:
        print(message, file=sys.stderr if code and opts.action != "status" else sys.stdout)
    return code
