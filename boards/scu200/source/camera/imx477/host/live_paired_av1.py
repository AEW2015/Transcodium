"""Display matched encoder input and decoded SCU200 AV1 during capture."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import count
import os
from pathlib import Path
from queue import Queue
import struct
import subprocess
import sys
from tempfile import TemporaryFile
from contextlib import ExitStack

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "host"))

from camera_quality_capture import (FOOTER, FRAME_BYTES, IVF_FRAME, IVF_HEADER, PAIR_FORMAT,
                                    VISIBLE_HEIGHT, split_pair, submit_frames)
from capture import Codec
from capture_camera_av1 import CODED_HEIGHT, FPS, WIDTH
from live_quality import comparison_jpeg
from rolling_vmaf import WINDOW_FRAMES, YUV420_BYTES, find_vmaf, score_window


def visible_i420(frame):
    """Crop the bottom padding independently for each plane."""
    luma_coded = WIDTH * CODED_HEIGHT
    luma_visible = WIDTH * VISIBLE_HEIGHT
    chroma_coded = luma_coded // 4
    chroma_visible = luma_visible // 4
    cr = luma_coded + chroma_coded
    return b"".join((frame[:luma_visible],
                     frame[luma_coded:luma_coded + chroma_visible],
                     frame[cr:cr + chroma_visible]))


def live(device, output, show_frame, show_rates, *, frames=150, measure_vmaf=True, save_raw=False):
    """Choose the paired capture path from the format advertised over PCIe."""
    with Path(device).open("r+b", buffering=0) as fd:
        request = Codec(fd.fileno()).input_format.to_bytes(4, "little")

    if request in (b"cam3", b"cam5"):
        from live_cam3 import live as live_sensor_timed

        capture = live_sensor_timed
    elif request == PAIR_FORMAT:
        capture = live_legacy
    else:
        raise RuntimeError(f"SCU200 reports camera format {request!r}. "
                           "Use a paired image that advertises cam2, cam3, or cam5.")
    return capture(device, output, show_frame, show_rates,
                   frames=frames, measure_vmaf=measure_vmaf, save_raw=save_raw)


def live_legacy(device, output, show_frame, show_rates, *, frames=150, measure_vmaf=True, save_raw=False):
    if frames < 1:
        raise ValueError("frames must be positive")
    vmaf_binary = find_vmaf() if measure_vmaf else None
    docker = ["docker", "run", "--rm", "-i", "--init", "--network", "none",
              "--user", f"{os.getuid()}:{os.getgid()}"]
    ffmpeg = ["--entrypoint", "ffmpeg", "scu200-fpga:2026.2", "-nostdin", "-v", "error", "-xerror"]
    decode = docker + ffmpeg + [
        "-f", "ivf", "-probesize", "32", "-analyzeduration", "0",
        "-c:v", "libdav1d", "-threads", "1", "-max_frame_delay", "1", "-i", "pipe:0",
        "-vf", f"crop={WIDTH}:{VISIBLE_HEIGHT}:0:0",
        "-fps_mode", "passthrough", "-threads", "1", "-pix_fmt", "yuv420p",
        "-f", "rawvideo", "-flush_packets", "1", "pipe:1",
    ]

    with Path(device).open("r+b", buffering=0) as fd:
        codec = Codec(fd.fileno())
        if (codec.input_format != int.from_bytes(PAIR_FORMAT, "little")
                or codec.capacity <= FRAME_BYTES + FOOTER.size):
            raise RuntimeError("Load the paired SCU200 camera image to use this notebook.")
        output = Path(output).resolve()
        output.mkdir(parents=True, exist_ok=False)
        ivf = output / "camera-fpga-av1.ivf"
        references = Queue(maxsize=16)
        previews = deque(maxlen=1)
        rates = previous = None
        captured = payload_bytes = 0
        first_time = last_time = None

        with (ivf.open("w+b") as recording, TemporaryFile() as log,
              ThreadPoolExecutor(max_workers=2) as workers, ExitStack() as files,
              subprocess.Popen(decode, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=log) as decoder):
            raw_recording = files.enter_context((output / "reference.i420").open("wb")) if save_raw else None
            header = IVF_HEADER.pack(b"DKIF", 0, IVF_HEADER.size, b"AV01", WIDTH,
                                     CODED_HEIGHT, FPS, 1, 0, 0)
            recording.write(header)

            def render():
                window = deque(maxlen=WINDOW_FRAMES)
                task = None
                score = None
                with decoder.stdout:
                    for frame in count():
                        decoded = decoder.stdout.read(YUV420_BYTES)
                        if not decoded:
                            return frame
                        if len(decoded) != YUV420_BYTES:
                            raise RuntimeError("FPGA AV1 decoder returned a partial picture")
                        source_id, raw = references.get(timeout=5)
                        if source_id != frame:
                            raise RuntimeError(f"Camera frame pair out of order at {frame}")
                        if vmaf_binary:
                            window.append((raw, decoded))
                            if task is not None and task.done():
                                score = task.result()
                                task = None
                            if len(window) == WINDOW_FRAMES and task is None:
                                task = workers.submit(score_window, vmaf_binary, tuple(window),
                                                      planar_input=True)
                                window.clear()
                        previews.append(comparison_jpeg(raw, decoded, rates, score,
                                                        bool(vmaf_binary), planar_input=True))

            renderer = workers.submit(render)

            def on_completed(frame_id, elapsed, data):
                nonlocal rates, previous, captured, payload_bytes, first_time, last_time
                if renderer.done():
                    renderer.result()
                    raise RuntimeError("FPGA AV1 preview ended early")
                packet, pixels = split_pair(data)
                if raw_recording is not None:
                    raw_recording.write(pixels)
                references.put((frame_id, visible_i420(pixels)), timeout=5)
                packet_header = IVF_FRAME.pack(len(packet), frame_id)
                recording.write(packet_header)
                recording.write(packet)
                captured += 1
                payload_bytes += len(packet)
                if previous is None:
                    first_time = elapsed
                    previous = elapsed, captured, payload_bytes
                last_time = elapsed
                old_time, old_frames, old_bytes = previous
                if elapsed - old_time >= 1:
                    interval = elapsed - old_time
                    fps = (captured - old_frames) / interval
                    av1_bytes = payload_bytes - old_bytes
                    rates = {"capture_fps": fps,
                             "raw_mb_s": fps * FRAME_BYTES / 1e6,
                             "pcie_mb_s": fps * (FRAME_BYTES + FOOTER.size) / 1e6
                             + av1_bytes / interval / 1e6,
                             "av1_mbps": av1_bytes * 8 / interval / 1e6}
                    previous = elapsed, captured, payload_bytes
                    show_rates(rates)
                decoder.stdin.write(packet_header)
                decoder.stdin.write(packet)
                decoder.stdin.flush()
                if previews:
                    show_frame(previews.popleft())

            try:
                decoder.stdin.write(header)
                submit_frames(codec, frames, None, on_completed)
            except KeyboardInterrupt:
                pass
            finally:
                try:
                    decoder.stdin.close()
                except BrokenPipeError:
                    pass
                try:
                    decoder.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    decoder.kill()
                    decoder.wait()
                recording.seek(24)
                recording.write(struct.pack("<I", captured))
                log.seek(0)
                (output / "ffmpeg.log").write_bytes(log.read())

            decoded = renderer.result()
            if decoder.returncode or not captured or decoded != captured:
                raise RuntimeError(f"Decoded {decoded} of {captured} pairs. See {output / 'ffmpeg.log'}.")
            if previews:
                show_frame(previews.popleft())

    elapsed = last_time - first_time
    fps = (captured - 1) / elapsed if elapsed > 0 else 0.0
    return {"captured_frames": captured, "decoded_preview_pairs": decoded, "capture_fps": fps,
            "av1_payload_bytes": payload_bytes, "av1_path": ivf}
