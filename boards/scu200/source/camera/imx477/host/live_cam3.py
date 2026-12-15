"""Capture sensor-timed pairs with bounded recording, decode and preview queues."""
import argparse
from collections import deque
import hashlib
import json
import os
from pathlib import Path
from queue import Queue, Full, Empty
import shutil
import struct
import subprocess
import sys
import threading

_DRIVER = str(Path(__file__).resolve().parents[3] / 'host')
if _DRIVER not in sys.path:
    sys.path.insert(0, _DRIVER)

from capture import Codec
from camera_quality_capture import FRAME_BYTES, IVF_HEADER, IVF_FRAME, submit_frames
from capture_camera_av1 import WIDTH, CODED_HEIGHT, FPS
from paired_frames import Pairer, PairRecorder, parse_cpr3, parse_cpr5
from cam6 import CameraProfile, MIN_RESULT_BYTES, parse_cpr6
YUV420_BYTES = 1920 * 1080 * 3 // 2
WINDOW_FRAMES = 8

def visible_i420(frame):
    y = WIDTH * CODED_HEIGHT
    visible = WIDTH * 1080
    return b''.join((frame[:visible], frame[y:y + visible // 4],
                     frame[y + y // 4:y + y // 4 + visible // 4]))


FORMAT = int.from_bytes(b'cam3', 'little')
PAIR_FORMATS = {FORMAT: (b'cam3', parse_cpr3),
                int.from_bytes(b'cam5', 'little'): (b'cam5', parse_cpr5),
                int.from_bytes(b'cam6', 'little'): (b'cam6', parse_cpr6)}
END = object()


def _format_name(codec):
    return codec.input_format.to_bytes(4, 'little').decode('ascii', errors='replace')


def camera_format(device):
    """Read the driver's FourCC without submitting a request or resetting the queue."""
    with Path(device).open('rb', buffering=0) as fd:
        return _format_name(Codec(fd.fileno()))


def live(device, output, show_frame=None, show_rates=None, *, frames=120, measure_vmaf=False,
         save_raw=False, queue_capacity=32, evidence_path=None, epoch=0, av1_sample_frames=None,
         raw_sha256=False, on_decoded=None, required_format=None, cam6_profile=None):
    """Optionally send every verified pair and visible decoded I420 to a fast observer.

    The observer runs on the decode thread, before the lossy preview queue.
    Queue long-running work outside this callback.
    """
    if frames < 1 or queue_capacity < 1 or epoch < 0:
        raise ValueError('frames and queue capacity must be positive and epoch nonnegative')
    if measure_vmaf:
        from rolling_vmaf import find_vmaf, score_window
        vmaf_binary = find_vmaf()
    else:
        vmaf_binary = None
    if show_frame:
        import cv2
        from live_quality import comparison_jpeg

        # Warm OpenCV before starting the camera so its lazy initialization
        # cannot interrupt queue replenishment after the first preview.
        cv2.setNumThreads(1)
        neutral = b'\x80' * YUV420_BYTES
        comparison_jpeg(neutral, neutral, None, planar_input=True)
    local_ffmpeg = Path(sys.executable).with_name('ffmpeg')
    ffmpeg = os.environ.get('SCU200_CAMERA_FFMPEG') or (
        str(local_ffmpeg) if os.access(local_ffmpeg, os.X_OK) else shutil.which('ffmpeg')
    )
    decode = [ffmpeg] if ffmpeg else [
        'docker', 'run', '--rm', '-i', '--init', '--network', 'none', '--user',
        f'{os.getuid()}:{os.getgid()}', '--entrypoint', 'ffmpeg', 'scu200-fpga:2026.2',
    ]
    needs_pixels = bool(show_frame or vmaf_binary or on_decoded)
    decode += ['-nostdin', '-v', 'error', '-xerror', '-f', 'ivf', '-probesize', '32',
               '-analyzeduration', '0', '-c:v', 'libdav1d', '-threads', '4',
               '-max_frame_delay', '1', '-i', 'pipe:0', '-vf', 'crop=1920:1080:0:0',
               '-fps_mode', 'passthrough', '-threads', '1', '-pix_fmt', 'yuv420p',
               '-f', 'rawvideo' if needs_pixels else 'framecrc', '-flush_packets', '1', 'pipe:1']
    output = Path(output).resolve()
    recorder = PairRecorder(output, WIDTH, CODED_HEIGHT, save_raw=save_raw,
                            av1_sample_frames=av1_sample_frames)
    evidence_path = Path(evidence_path) if evidence_path else output / 'pairs.jsonl'
    work, references, previews = Queue(queue_capacity), Queue(queue_capacity), Queue(1)
    vmaf_requests = Queue(1)
    vmaf_scores = deque(maxlen=1)
    counters = dict(capture_drops=0, dma_drops=None, pairing_drops=0, raw_overflows=None,
                    preview_drops=0, queue_high_water=0, queue_capacity=queue_capacity,
                    sensor_id_gaps=0, decoded=0)
    failures = []
    pairer = Pairer(max_pending=queue_capacity)
    previous_id = None
    start = last = None
    total_raw = total_av1 = captured = 0
    first_raw = first_av1 = 0
    lock = threading.Lock()
    stop = threading.Event()
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence = evidence_path.open('w')
    log = (output / 'ffmpeg.log').open('w+b')
    decoder = subprocess.Popen(decode, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)

    def fail(error):
        failures.append(error)
        stop.set()

    def put_bounded(queue, item):
        while not stop.is_set():
            try:
                queue.put(item, timeout=.1)
                return
            except Full:
                continue
        raise RuntimeError('pipeline stopped')

    def recording_worker():
        try:
            header = IVF_HEADER.pack(b'DKIF', 0, IVF_HEADER.size, b'AV01', WIDTH, CODED_HEIGHT, FPS, 1, 0, 0)
            decoder.stdin.write(header)
            while True:
                try:
                    pair = work.get(timeout=.1)
                except Empty:
                    if stop.is_set(): break
                    continue
                if pair is END:
                    break
                recorder.write(pair)
                put_bounded(references, pair)
                packet = pair.av1.payload
                decoder.stdin.write(IVF_FRAME.pack(len(packet), len(recorder.frames) - 1))
                decoder.stdin.write(packet)
                decoder.stdin.flush()
            decoder.stdin.close()
        except Exception as exc:
            fail(exc)
            try: decoder.stdin.close()
            except Exception: pass

    def decode_worker():
        try:
            while True:
                decoded = decoder.stdout.read(YUV420_BYTES) if needs_pixels else decoder.stdout.readline()
                if not decoded:
                    break
                if needs_pixels:
                    size = len(decoded)
                else:
                    if decoded.startswith(b'#'):
                        continue
                    _, _, pts, _, size, _ = decoded.split(b',', 5)
                    if int(pts) != counters['decoded']:
                        raise RuntimeError('decoder returned a missing or out-of-order picture')
                    size = int(size)
                if size != YUV420_BYTES:
                    raise RuntimeError('decoder returned a partial picture')
                pair = references.get(timeout=10)
                raw = pair.raw
                event = dict(type='pair', sensor_frame_id=raw.frame_id, raw_frame_id=raw.frame_id,
                             av1_frame_id=pair.av1.frame_id, epoch=raw.epoch,
                             capture_timestamp_ns=raw.timestamp * 1_000_000_000 // raw.timestamp_hz,
                             raw_bytes=len(raw.payload), av1_bytes=len(pair.av1.payload),
                             raw_complete=True, av1_complete=True, decoded=True,
                             width=raw.width, height=raw.visible_height, coded_height=raw.coded_height)
                if raw_sha256:
                    event['raw_sha256'] = hashlib.sha256(raw.payload).hexdigest()
                evidence.write(json.dumps(event) + '\n')
                with lock: counters['decoded'] += 1
                if on_decoded is not None:
                    on_decoded(pair, decoded)
                if show_frame or show_rates or vmaf_binary:
                    try: previews.put_nowait((pair, decoded))
                    except Full:
                        with lock: counters['preview_drops'] += 1
        except Exception as exc:
            fail(exc)

    def vmaf_worker():
        try:
            while True:
                frames_to_score = vmaf_requests.get()
                if frames_to_score is END:
                    return
                vmaf_scores.append(score_window(vmaf_binary, frames_to_score, planar_input=True))
        except Exception as exc:
            fail(exc)

    def preview_worker():
        window = deque(maxlen=WINDOW_FRAMES)
        try:
            while True:
                item = previews.get()
                if item is END: break
                pair, decoded = item
                raw = visible_i420(pair.raw.payload) if needs_pixels else None
                if vmaf_binary:
                    window.append((raw, decoded))
                    if len(window) == WINDOW_FRAMES:
                        try:
                            vmaf_requests.put_nowait(tuple(window))
                            window.clear()
                        except Full:
                            pass
                if show_rates:
                    show_rates(rates())
                if show_frame:
                    score = vmaf_scores[-1] if vmaf_scores else None
                    show_frame(comparison_jpeg(raw, decoded, rates(), score, bool(vmaf_binary), planar_input=True))
        except Exception as exc:
            fail(exc)

    def rates():
        elapsed = last - start if start is not None and last is not None else 0
        with lock: drops = counters['preview_drops']
        return dict(capture_fps=(captured - 1) / elapsed if elapsed else 0,
                    raw_mb_s=(total_raw - first_raw) / elapsed / 1e6 if elapsed else 0,
                    pcie_mb_s=(total_raw + total_av1 - first_raw - first_av1) / elapsed / 1e6 if elapsed else 0,
                    av1_mbps=(total_av1 - first_av1) * 8 / elapsed / 1e6 if elapsed else 0,
                    capture_drops=counters['capture_drops'], preview_drops=drops)

    threads = [threading.Thread(target=f, daemon=True) for f in (recording_worker, decode_worker, preview_worker)]
    scorer = threading.Thread(target=vmaf_worker, daemon=True) if vmaf_binary else None
    if scorer:
        scorer.start()
    for thread in threads: thread.start()
    error = None
    try:
        with Path(device).open('r+b', buffering=0) as fd:
            codec = Codec(fd.fileno())
            if required_format is not None and _format_name(codec) != required_format:
                raise RuntimeError(f'Required {required_format}, device reports {_format_name(codec)!r}')
            if codec.input_format not in PAIR_FORMATS or codec.capacity <= FRAME_BYTES + 64:
                raise RuntimeError('A sensor-timed cam3, cam5 or cam6 paired image is required')
            camera_request, parse_pair = PAIR_FORMATS[codec.input_format]
            if cam6_profile is not None:
                if camera_request != b'cam6':
                    raise RuntimeError('The selected profile requires cam6')
                parse_pair = cam6_profile
            elif camera_request == b'cam6':
                parse_pair = CameraProfile()
            if camera_request == b'cam6' and codec.capacity < MIN_RESULT_BYTES:
                raise RuntimeError('SCU200 result slot is too small for a cam6 pair')
            def completed(request_id, elapsed, payload):
                nonlocal previous_id, start, last, total_raw, total_av1, captured, first_raw, first_av1
                if failures: raise failures[0]
                # Request tags and sensor IDs are independently validated.
                for result in parse_pair(payload, epoch):
                    pair = pairer.push(result)
                if pair is None: raise RuntimeError('Camera result did not provide both streams')
                sensor_id = pair.raw.frame_id
                if previous_id is not None:
                    if sensor_id <= previous_id: raise RuntimeError('sensor ID repeated or reordered')
                    counters['sensor_id_gaps'] += sensor_id - previous_id - 1
                    counters['capture_drops'] += sensor_id - previous_id - 1
                previous_id = sensor_id
                if start is None:
                    start = elapsed
                    first_raw, first_av1 = len(pair.raw.payload), len(pair.av1.payload)
                last = elapsed
                captured += 1
                total_raw += len(pair.raw.payload)
                total_av1 += len(pair.av1.payload)
                try: work.put_nowait(pair)
                except Full:
                    counters['pairing_drops'] += 1
                    raise RuntimeError('recording queue full; capture stopped without silently dropping a pair')
                counters['queue_high_water'] = max(counters['queue_high_water'], work.qsize())
            submit_frames(codec, frames, None, completed, camera_request=camera_request)
            pairer.finish()
    except BaseException as exc:
        error = exc
    finally:
        try: put_bounded(work, END)
        except Exception: pass
        threads[0].join(timeout=30)
        if threads[0].is_alive(): fail(TimeoutError('recording worker did not finish'))
        try: decoder.wait(timeout=30)
        except subprocess.TimeoutExpired:
            decoder.kill(); decoder.wait(); fail(TimeoutError('decoder did not finish'))
        threads[1].join(timeout=10)
        if threads[1].is_alive(): fail(TimeoutError('decoder reader did not finish'))
        else: decoder.stdout.close()
        try: previews.put_nowait(END)
        except Full:
            try:
                previews.get_nowait()
                counters['preview_drops'] += 1
            except Empty:
                pass
            previews.put_nowait(END)
        threads[2].join(timeout=30)
        if threads[2].is_alive(): fail(TimeoutError('preview did not finish'))
        if scorer:
            try:
                vmaf_requests.get_nowait()
            except Empty:
                pass
            vmaf_requests.put_nowait(END)
            scorer.join(timeout=25)
            if scorer.is_alive(): fail(TimeoutError('VMAF scorer did not finish'))
        if decoder.returncode: fail(RuntimeError(f'decoder failed: {decoder.returncode}'))
        if counters['decoded'] != captured: fail(RuntimeError('decoded frame count differs from capture'))
        evidence.write(json.dumps(dict(type='summary', **counters)) + '\n')
        evidence.close()
        log.close()
        manifest = recorder.close(counters)
    if error: raise error
    if failures: raise failures[0]
    return dict(captured_frames=captured, decoded_preview_pairs=counters['decoded'],
                capture_fps=rates()['capture_fps'], av1_payload_bytes=total_av1,
                camera_format=camera_request.decode('ascii'),
                av1_path=output / 'camera-fpga-av1.ivf', evidence_path=evidence_path,
                counters=counters, manifest=manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('device', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--frames', type=int, default=120, help='use 1800 for minute test; 36001 for 20 minutes')
    parser.add_argument('--queue-capacity', type=int, default=32)
    parser.add_argument('--epoch', type=int, default=0, help='host acquisition/reset generation')
    parser.add_argument('--save-raw', action='store_true')
    parser.add_argument('--required-format', choices=('cam3', 'cam5', 'cam6'),
                        help='Check the loaded image before submitting a camera request')
    parser.add_argument('--raw-sha256', action='store_true',
                        help='include the SHA-256 of each complete padded I420 frame in its pair event')
    parser.add_argument('--av1-sample-frames', type=int,
                        help='retain only this many native AV1 packets while decoding and counting all pairs')
    parser.add_argument('--evidence-path', type=Path)
    args = parser.parse_args()
    result = live(args.device, args.output, frames=args.frames, queue_capacity=args.queue_capacity,
                  epoch=args.epoch, save_raw=args.save_raw, evidence_path=args.evidence_path,
                  av1_sample_frames=args.av1_sample_frames, raw_sha256=args.raw_sha256,
                  required_format=args.required_format)
    print(json.dumps({k: str(v) if isinstance(v, Path) else v for k, v in result.items() if k != 'manifest'}, indent=2))


if __name__ == '__main__': main()
