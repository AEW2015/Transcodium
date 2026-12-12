"""Capture matched camera frames or replay their I420 pixels through FPGA AV1."""
import argparse
from contextlib import ExitStack
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import time

from capture import Codec
from capture_camera_av1 import CODED_HEIGHT, FPS, WIDTH

VISIBLE_HEIGHT = 1080
FRAME_BYTES = WIDTH * CODED_HEIGHT * 3 // 2
PAIR_FORMAT = b"cam2"
REPLAY_FORMAT = b"i421"
FOOTER = struct.Struct("<4sHHIIHHHHQ")
IVF_HEADER = struct.Struct("<4sHH4sHHIIII")
IVF_FRAME = struct.Struct("<IQ")


def split_pair(payload):
    if len(payload) <= FRAME_BYTES + FOOTER.size:
        raise ValueError("Truncated FPGA camera pair")
    magic, version, footer_size, av1_size, raw_size, width, height, coded_height, flags, reserved = (
        FOOTER.unpack_from(payload, len(payload) - FOOTER.size))
    if ((magic, version, footer_size) != (b"CPR2", 1, FOOTER.size)
            or (width, height, coded_height) != (WIDTH, VISIBLE_HEIGHT, CODED_HEIGHT)
            or flags or reserved or raw_size != FRAME_BYTES or not av1_size
            or av1_size + raw_size + footer_size != len(payload)):
        raise ValueError("Invalid FPGA camera pair footer or geometry")
    data = memoryview(payload)
    return data[:av1_size], data[av1_size:av1_size + raw_size]


def load_reference(manifest_path):
    manifest = json.loads(manifest_path.read_text())
    if (manifest.get("schema_version") != 1 or manifest.get("pixel_format") != "yuv420p"
            or manifest.get("coded_width") != WIDTH or manifest.get("visible_width") != WIDTH
            or manifest.get("coded_height") != CODED_HEIGHT
            or manifest.get("visible_height") != VISIBLE_HEIGHT
            or manifest.get("fps") != {"numerator": FPS, "denominator": 1}
            or manifest.get("color") != {"matrix": "bt709", "range": "limited"}):
        raise ValueError("Reference manifest does not describe SCU200 camera I420")
    frames = manifest["frames"]
    if not frames:
        raise ValueError("Reference contains no frames")
    for index, frame in enumerate(frames):
        if (tuple(frame[key] for key in ("frame_id", "reference_frame_id", "av1_frame_id", "pts"))
                != (index, index, index, index) or frame["reference_offset"] != index * FRAME_BYTES):
            raise ValueError(f"Reference frame {index} is not consecutive or aligned")
    source = manifest_path.parent / manifest["reference_path"]
    if source.stat().st_size != len(frames) * FRAME_BYTES:
        raise ValueError("Reference length differs from its manifest")
    return manifest, source


def submit_frames(codec, count, source, on_completed, *, camera_request=PAIR_FORMAT):
    codec.reset()
    started = progress = time.monotonic()
    submitted = completed = 0
    request = None
    while completed < count:
        while submitted < count and submitted - completed < codec.queue_depth:
            if request is None:
                request = camera_request if source is None else source.read(FRAME_BYTES)
                if source is not None and len(request) != FRAME_BYTES:
                    raise ValueError("Replay reference ended before the expected frame count")
            if codec.enqueue(request, submitted, submitted) is None:
                break
            submitted += 1
            request = None
        result = codec.reap()
        if result is None:
            if time.monotonic() - progress > 3:
                raise TimeoutError(f"FPGA did not complete frame {completed}")
            time.sleep(0.001)
            continue
        _, _, job, payload = result
        if (not payload or job.result_tag != completed or job.result_pts != completed
                or (completed == 0 and not job.flags & 1)):
            raise RuntimeError(f"FPGA completion failed at frame {completed}, tag={job.result_tag}, "
                               f"pts={job.result_pts}, status={job.status:#x}, error={job.error_code:#x}")
        progress = time.monotonic()
        on_completed(completed, progress - started, payload)
        completed += 1


def capture(args):
    replay = args.reference_manifest is not None
    if replay:
        original, source_path = load_reference(args.reference_manifest)
        count, clip_id, split = len(original["frames"]), original["clip_id"], original["split"]
    else:
        count, clip_id, split = args.frames, args.clip_id, args.split
    with args.image.open("rb") as image:
        image_hash = hashlib.file_digest(image, "sha256").hexdigest()
    manifest = {
        "schema_version": 1, "clip_id": clip_id, "split": split, "qindex": args.qindex,
        "capture_mode": "replay" if replay else "paired",
        "pixel_format": "yuv420p", "visible_width": WIDTH, "visible_height": VISIBLE_HEIGHT,
        "coded_width": WIDTH, "coded_height": CODED_HEIGHT,
        "fps": {"numerator": FPS, "denominator": 1}, "color": {"matrix": "bt709", "range": "limited"},
        "reference_path": "reference.i420", "av1_path": "camera-fpga-av1.ivf",
        "image_sha256": image_hash, "frames": [],
    }
    with ExitStack() as resources:
        device = resources.enter_context(args.device.open("r+b", buffering=0))
        codec = Codec(device.fileno())
        if (codec.input_format != int.from_bytes(REPLAY_FORMAT if replay else PAIR_FORMAT, "little")
                or codec.queue_depth != 2 or (replay and codec.input_capacity < FRAME_BYTES)
                or (not replay and codec.capacity <= FRAME_BYTES + FOOTER.size)):
            raise RuntimeError("The PCIe device does not expose the expected camera quality interface")
        args.output.mkdir(parents=True, exist_ok=False)
        reference_path = args.output / manifest["reference_path"]
        raw_hash = hashlib.sha256()
        if replay:
            try:
                os.link(source_path, reference_path)
            except OSError as failure:
                if failure.errno != errno.EXDEV:
                    raise
                shutil.copyfile(source_path, reference_path)
            source = resources.enter_context(reference_path.open("rb"))
            expected_hash = original.get("reference_sha256")
            reference_hash = hashlib.file_digest(source, "sha256").hexdigest()
            if expected_hash and reference_hash != expected_hash:
                raise ValueError("Replay input hash differs from the saved reference")
            source.seek(0)
        else:
            source = None
            reference = resources.enter_context(reference_path.open("wb"))
        av1 = resources.enter_context((args.output / manifest["av1_path"]).open("w+b"))
        av1.write(IVF_HEADER.pack(b"DKIF", 0, IVF_HEADER.size, b"AV01", WIDTH, CODED_HEIGHT,
                                  FPS, 1, 0, 0))

        def on_completed(frame_id, elapsed, payload):
            if replay:
                packet = payload
            else:
                packet, pixels = split_pair(payload)
                reference.write(pixels)
                raw_hash.update(pixels)
            av1.write(IVF_FRAME.pack(len(packet), frame_id))
            av1.write(packet)
            manifest["frames"].append({
                "frame_id": frame_id, "reference_frame_id": frame_id, "av1_frame_id": frame_id,
                "pts": frame_id, "reference_offset": frame_id * FRAME_BYTES,
                "av1_packet_bytes": len(packet), "completion_time_s": elapsed,
            })

        try:
            submit_frames(codec, count, source, on_completed)
        finally:
            av1.seek(24)
            av1.write(struct.pack("<I", len(manifest["frames"])))
    manifest["reference_sha256"] = reference_hash if replay else raw_hash.hexdigest()
    manifest_path = args.output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--image", type=Path, required=True, help="Programmed PDI recorded for provenance")
    parser.add_argument("--qindex", type=int, choices=(96, 88, 80), required=True)
    parser.add_argument("--reference-manifest", type=Path, help="Replay exactly these saved camera frames")
    parser.add_argument("--clip-id")
    parser.add_argument("--split", choices=("tuning", "acceptance"))
    parser.add_argument("--frames", type=int, default=120)
    args = parser.parse_args()
    if args.reference_manifest is None and (not args.clip_id or not args.split or args.frames < 1):
        parser.error("paired capture requires --clip-id, --split, and a positive --frames")
    path = capture(args)
    print(path)


if __name__ == "__main__":
    main()
