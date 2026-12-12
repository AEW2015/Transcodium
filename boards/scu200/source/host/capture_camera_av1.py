"""Capture native AV1 packets from the SCU200 IMX477 image over PCIe."""
import argparse
import json
from pathlib import Path
import struct
import time

from capture import Codec

CAMERA_INPUT = int.from_bytes(b"cam1", "little")
REQUEST = b"cam1"
FPS = 30
WIDTH, CODED_HEIGHT = 1920, 1088


def capture_camera(device, output, frames=None, *, seconds=None, on_packet=None):
    with device.open("rb+", buffering=0) as stream:
        codec = Codec(stream.fileno())
        if codec.input_format != CAMERA_INPUT or codec.queue_depth != 2 or codec.capacity < 320 * 1024:
            raise RuntimeError("The PCIe endpoint is not the IMX477 high-quality AV1 image")
        codec.reset()

        output.mkdir(parents=True, exist_ok=False)
        total_bytes = completed = submitted = 0
        first_payload_bytes = 0
        first_completion = last_completion = None
        start = time.monotonic()
        with (output / "camera-fpga-av1.ivf").open("w+b") as recording:
            recording.write(struct.pack("<4sHH4sHHIIII", b"DKIF", 0, 32,
                                        b"AV01", WIDTH, CODED_HEIGHT, FPS, 1, 0, 0))
            try:
                while frames is None or completed < frames:
                    if seconds is not None and completed and time.monotonic() - start >= seconds:
                        break
                    while ((frames is None or submitted < frames)
                           and submitted - completed < codec.queue_depth):
                        if codec.enqueue(REQUEST, submitted, submitted) is None:
                            break
                        submitted += 1
                    if submitted == completed:
                        raise RuntimeError("SCU200 rejected a request with an empty queue")
                    result = codec.reap()
                    if result is None:
                        if time.monotonic() - (last_completion or start) >= 3:
                            raise TimeoutError("Timed out waiting for a camera frame")
                        time.sleep(0.001)
                        continue
                    _, _, job, packet = result
                    if (not packet or job.result_tag != completed or job.result_pts != completed
                            or (completed == 0 and not job.flags & 1)):
                        raise RuntimeError(f"Invalid FPGA completion for frame {completed}, status "
                                           f"{job.status:#x}, error {job.error_code:#x}, tag {job.result_tag}")
                    recording.write(struct.pack("<IQ", len(packet), completed))
                    recording.write(packet)
                    now = time.monotonic()
                    if first_completion is None:
                        first_completion = now
                        first_payload_bytes = len(packet)
                    last_completion = now
                    total_bytes += len(packet)
                    completed += 1
                    if on_packet is not None:
                        on_packet(packet, completed - 1, now)
            except KeyboardInterrupt:
                pass
            finally:
                recording.seek(24)
                recording.write(struct.pack("<I", completed))

    measured_seconds = last_completion - first_completion if completed >= 2 else 0
    stats = {
        "submitted_frames": submitted,
        "captured_frames": completed,
        "av1_payload_bytes": total_bytes,
        "av1_mbps_at_30_fps": 8 * FPS * total_bytes / max(1, completed) / 1e6,
        "steady_fps": (completed - 1) / measured_seconds if measured_seconds else 0,
        "steady_av1_mbps": (8 * (total_bytes - first_payload_bytes) / measured_seconds / 1e6
                            if measured_seconds else 0),
    }
    (output / "metrics.json").write_text(json.dumps(stats, indent=2) + "\n")
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--frames", type=int, default=120)
    args = parser.parse_args()
    if args.frames < 1:
        parser.error("--frames must be positive")
    print(json.dumps(capture_camera(args.device, args.output, args.frames), indent=2))


if __name__ == "__main__":
    main()
