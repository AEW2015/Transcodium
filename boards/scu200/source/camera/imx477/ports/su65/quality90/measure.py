#!/usr/bin/env python3
"""Measure saved quality90 SCU200 pairs or replay jobs without accessing the board."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PORTS = HERE.parents[1]
CAMERA = PORTS.parent
sys.path[:0] = [str(PORTS/"fixtures"), str(CAMERA/"verify")]
from check import FFMPEG, file_hash, require
from prepare_overlap_quality import prepare
from score_fpga_av1 import IVF_FRAME, IVF_HEADER, score


PERIODS = {"quality90": 0, "quality90g30": 30}
# Fixed av1_hd_headers bytes for 1920x1088, single-tile Q80. Check the
# uncompressed frame header as well as the presence of a sequence OBU.
SEQUENCE = bytes.fromhex("0a0b00000042abbfc3f0000020")
KEY = bytes.fromhex("120efe086f7fea00000020")
INTER = bytes.fromhex("38020000083bf821b82ffd4000000200")


def packet_is_key(packet, index):
    require(packet.startswith(b"\x12\x00"), f"missing temporal delimiter at {index}")
    sequence = packet.startswith(SEQUENCE, 2)
    start = 2 + (len(SEQUENCE) if sequence else 0)
    require(packet[start:start+1] == b"\x32", f"missing OBU_FRAME at {index}")
    # Parse the frame OBU size. The 192 KiB profile uses at most three
    # LEB128 bytes. A delimiter byte pattern inside compressed data is inert.
    size = 0
    for k, byte in enumerate(packet[start+1:start+4]):
        size |= (byte & 127) << (7*k)
        if not (byte & 128):
            payload = start+2+k
            break
    else:
        raise ValueError(f"bad frame length at {index}")
    require(size == len(packet)-payload, f"frame length mismatch at {index}")
    key = packet.startswith(KEY, payload)
    require(key or packet.startswith(INTER, payload), f"unexpected Q80 frame header at {index}")
    require(key == sequence, f"sequence and frame type disagree at {index}")
    require(size > len(KEY if key else INTER), f"missing tile at {index}")
    return key


def check_cadence(capture, variant):
    """Use the recorded IVF in delivery order, independent of sensor ID or PTS origin."""
    period = PERIODS[variant]
    data = json.loads((capture/"manifest.json").read_text())
    frames = data["frames"]
    keys = []
    with (capture/data["av1_path"]).open("rb") as stream:
        header = stream.read(IVF_HEADER.size)
        require(len(header) == IVF_HEADER.size, "short IVF header")
        fields = IVF_HEADER.unpack(header)
        require(fields[:6] == (b"DKIF", 0, 32, b"AV01", 1920, 1088) and
                fields[8] == len(frames) > 0, "unexpected AV1 IVF geometry or frame count")
        digest = hashlib.sha256(header)
        for i, row in enumerate(frames):
            entry = stream.read(IVF_FRAME.size)
            require(len(entry) == IVF_FRAME.size, f"short IVF frame header at {i}")
            size, pts = IVF_FRAME.unpack(entry)
            # Bound reads by the tile capacity plus the longest key prefix and header.
            require(0 < size <= 192*1024+30 and size == row["av1_packet_bytes"] and
                    pts == row["pts"], f"IVF packet metadata mismatch at {i}")
            packet = stream.read(size)
            require(len(packet) == size, f"short IVF packet at {i}")
            digest.update(entry)
            digest.update(packet)
            key = packet_is_key(packet, i)
            expected = i % period == 0 if period else i == 0
            require(key == expected, f"{variant} expected {'key' if expected else 'inter'} at packet {i}")
            if key:
                keys.append(i)
        require(not stream.read(1), "trailing IVF data")
    return dict(variant=variant, keyframe_period=period, keyframe_indices=keys,
                keyframes=len(keys), packets=len(frames), ivf_sha256=digest.hexdigest())


def measure(capture, output):
    bench = capture.parent
    resources = json.loads((bench/"resources.json").read_text())
    image = Path(resources["image"])
    candidate = image.parents[2]
    mode, store, step, tiles, variant, fabric, reads = (candidate/"profile.txt").read_text().split()
    require((store, step, tiles, fabric) == ("bram192","route","1","split")
            and variant in PERIODS
            and mode == resources["mode"] and mode in ("paired-fast","replay"), "wrong build")
    pdi = image/"codec_shell.pdi"
    digest = file_hash(pdi)
    require(resources["route"]["passed"] and resources["sha256"]["codec_shell.pdi"] == digest and
            "SCU200 DONE=1" in (bench/"program.log").read_text(), "missing board evidence")
    paired = mode == "paired-fast"
    if paired:
        sensor = (bench/"sensor.log").read_text()
        for line in ("J31_ID=0x0477", "J31_TIMING frame_lines=2333 line_clocks=12000", "J31_STREAM_ENABLED"):
            require(line in sensor, "missing live J31 evidence for " + line)
    cadence = check_cadence(capture, variant)
    command = [sys.executable, "-B", PORTS/"fixtures/board_replay.py",
               "paired" if paired else "verify", capture, "--tiles", "1",
               "--oracle", HERE/("model/.oracle30" if variant == "quality90g30" else "model/.oracle")]
    if paired:
        command.extend(["--image", pdi])
    output.mkdir(exist_ok=False, parents=True)
    verified = json.loads(subprocess.check_output(command, text=True))
    require(cadence["ivf_sha256"] == verified["ivf_sha256"], "IVF changed during verification")
    verified["cadence"] = cadence
    (output/"verified.json").write_text(json.dumps(verified, indent=2)+"\n")
    manifest = capture/"manifest.json"
    if paired:
        manifest = prepare(manifest, output/"quality", pdi, capture.name, "tuning")
    metrics = score(manifest, output/"score")
    n = metrics["frames"]
    for key in ("decoded","q80_headers","oracle_tiles_matched","oracle_reconstructions_matched"):
        require(verified[key] == n, "incomplete " + key)
    require(metrics["reference_sha256"] == verified["i420_sha256"], "different source")
    require(metrics["image_sha256"] == verified["image_sha256"] == digest, "image mismatch")
    hz = verified["pts_fps"] if paired else verified["jobs_per_second"]
    counters = verified.get("counters", {})
    usage = resources["budgets"]["SU65P"]
    values = [entry["metrics"]["vmaf"] for entry in
              json.loads((output/"score/vmaf.json").read_text())["frames"]]
    require(len(values) == n and n >= 2, "incomplete per-frame scores")
    result = dict(source="live J31" if paired else "PCIe replay", board=bench.name,
                  candidate=candidate.name, frames=n, image_sha256=digest,
                  reference_sha256=metrics["reference_sha256"], model=metrics["model"],
                  mean_vmaf=metrics["mean_vmaf"], p05_vmaf=metrics["p05_vmaf"],
                  min_vmaf=min(values), frames_at_or_below_90=sum(v<=90 for v in values),
                  peak_frame_bytes=metrics["peak_frame_bytes"],
                  av1_mbps_nominal=metrics["av1_mbps_at_nominal_fps"],
                  fps=hz, max_interval_ms=metrics["maximum_frame_gap_ms"],
                  fps_basis="sensor ticks" if paired else "all jobs including startup",
                  cadence=cadence, confirmed_q80_frames=n, matching_tiles=n, matching_reconstructions=n,
                  within_su65p_85pct=usage["all_within_85pct"], usage=resources["usage"],
                  above_90_mean=metrics["mean_vmaf"]>90, at_least_30fps=hz>=30)
    if paired:
        result.update(counters=counters, raw_hashes=verified["raw_hashes_matched"],
                      all_drop_counters_available=all(counters.get(k) is not None
                                                      for k in ("dma_drops","raw_overflows")))
    else:
        result.update(first_ms=1000*verified["first_s"],
                      intervals_over_1_30_s=verified["intervals_over_1_30_s"])
    (output/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result, indent=2))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("capture", type=Path, help="a saved --save-raw live or i421 replay directory")
    p.add_argument("out", type=Path, nargs="?", help="new directory for measurements")
    p.add_argument("--cadence-only", choices=PERIODS, help="check recorded IVF only against this profile")
    a = p.parse_args()
    if a.cadence_only:
        if a.out is not None:
            p.error("omit the output directory for --cadence-only")
        print(json.dumps(check_cadence(a.capture, a.cadence_only), indent=2))
        return
    if a.out is None:
        p.error("the output directory is required for full measurements")
    os.environ["PATH"] = str(Path(FFMPEG).parent) + os.pathsep + os.environ["PATH"]
    tempfile.tempdir = str(a.capture.resolve().parent)
    result = measure(a.capture.resolve(), a.out.resolve())
    if not all(result[k] for k in ("within_su65p_85pct","above_90_mean","at_least_30fps")):
        raise SystemExit("One or more quality, throughput or budget goals missed. See result.json.")


if __name__ == "__main__":
    main()
