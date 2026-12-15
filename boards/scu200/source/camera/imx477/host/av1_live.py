"""Low-delay J31 AV1 viewer and loopback stream for the cam6 diagnostic."""
from collections import deque
from contextlib import contextmanager, ExitStack
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import math
import os
from pathlib import Path
import select
import shutil
import socket
import struct
import subprocess
import sys
from threading import Condition, Event, Thread
from time import monotonic, monotonic_ns, sleep
from typing import NamedTuple

import cv2
import numpy as np

from cam6 import MIN_RESULT_BYTES, parse_av1
from capture import Codec

TICKS = 187_500_000
IVF = struct.Struct('<IQ')
FILE_HEADER = struct.pack('<4sHH4sHHIIII', b'DKIF', 0, 32, b'AV01', 1920, 1088, 30, 1, 0, 0)


class Frame(NamedTuple):
    index: int
    sensor: int
    key: bool
    packet: bytes
    completed: int
    fps: float
    mbps: float
    gaps: int


class Channel:
    """Hold one key and the newest packet. Both cam6 profiles keep slot zero fixed."""
    def __init__(self):
        self.cv = Condition()
        self.stopped = Event()
        self.error = self.key = self.latest = None
        self.adaptive = None
        self.count = self.keys = self.gaps = self.total_bytes = 0
        self.start_tick = self.last_tick = None
        self.window = deque(maxlen=31)
        self.extract_ms = deque(maxlen=1800)

    def finish(self, error=None):
        with self.cv:
            if error is not None:
                self.error = error
            self.stopped.set()
            self.cv.notify_all()

    def publish(self, sensor, ticks, key, adaptive, packet, completed):
        with self.cv:
            if self.latest is None:
                if not key:
                    raise ValueError('Expected a keyframe after starting the camera queue')
                self.adaptive, self.start_tick = adaptive, ticks
            else:
                if self.adaptive != adaptive or sensor <= self.latest.sensor or ticks <= self.last_tick:
                    raise ValueError('Camera profile or sensor sequence changed during capture')
                self.gaps += sensor - self.latest.sensor - 1
            self.last_tick = ticks
            self.total_bytes += len(packet)
            self.window.append((ticks, self.total_bytes))
            first, previous_bytes = self.window[0]
            dt = (ticks-first)/TICKS
            fps = (len(self.window)-1)/dt if dt else 0
            mbps = 8e-6*(self.total_bytes-previous_bytes)/dt if dt else 0
            self.latest = Frame(self.count, sensor, key, packet, completed, fps, mbps, self.gaps)
            self.count += 1
            if key:
                self.keys += 1
                self.key = self.latest
            self.extract_ms.append((monotonic_ns()-completed)*1e-6)
            self.cv.notify_all()

    def next(self, previous):
        with self.cv:
            self.cv.wait_for(lambda: self.stopped.is_set() or
                             (self.latest is not None and self.latest.index > previous))
            if self.error is not None:
                raise self.error
            if self.latest is None or self.latest.index <= previous:
                return None
            # A late or slow reader needs the most recent key first. An inter
            # never refreshes the reference in either supported profile.
            return self.key if previous < self.key.index else self.latest


class Camera(Codec):
    def payload(self, job):
        if ((job.status & 7) != 2 or job.error_code or
                not MIN_RESULT_BYTES <= job.output_bytes <= self.capacity):
            raise RuntimeError(f'Bad camera completion {job.status:#x}, error {job.error_code:#x}')
        # Borrow the ioctl destination only until the next reap. parse_av1()
        # copies the compressed packet and never constructs an I420 picture.
        return memoryview(self.output).cast('B')[:job.output_bytes].toreadonly()


def capture(channel, device, frames=None):
    try:
        with device.open('r+b', buffering=0) as fd:
            codec = Camera(fd.fileno())
            if (codec.input_format.to_bytes(4,'little') != b'cam6' or codec.queue_depth != 2
                    or codec.capacity < MIN_RESULT_BYTES):
                raise RuntimeError('Load the fixed or adaptive J31 cam6 diagnostic on the SCU200')
            submitted = received = 0
            codec.reset()
            deadline = monotonic()+3
            # Two outstanding camera requests keep the hardware busy. Neither
            # preview rendering nor socket writes run on this thread.
            while True:
                while (not channel.stopped.is_set() and submitted-received < codec.queue_depth
                       and (frames is None or submitted < frames)):
                    if codec.enqueue(b'cam6', submitted & 0xffffffff, submitted) is None:
                        break
                    submitted += 1
                if received == submitted and (channel.stopped.is_set() or received == frames):
                    break
                result = codec.reap()
                if result is None:
                    if monotonic() > deadline:
                        raise TimeoutError('No cam6 completion for three seconds. Check J31 and the running image.')
                    sleep(.0005)
                    continue
                _, completed, job, buf = result
                if job.result_tag != (received & 0xffffffff) or job.result_pts != received:
                    raise RuntimeError('Out-of-order DMA completion')
                received += 1
                deadline = monotonic()+3
                if not channel.stopped.is_set():
                    channel.publish(*parse_av1(buf), completed)
        channel.finish()
    except OSError as exc:
        channel.finish(RuntimeError('The SCU200 is busy. Stop the other camera capture first.')
                       if exc.errno == errno.EBUSY else exc)
    except Exception as exc:
        channel.finish(exc)


class StreamHandler(BaseHTTPRequestHandler):
    """Serve native AV1 as IVF or low-overhead OBU data. No transcoding."""
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path not in ('/live.ivf', '/live.obu'):
            self.send_error(404)
            return
        ivf = self.path == '/live.ivf'
        self.connection.settimeout(1)
        self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)
        self.send_response(200)
        self.send_header('Content-Type', 'video/x-ivf' if ivf else 'video/av1')
        self.send_header('Cache-Control', 'no-store, no-transform')
        self.send_header('Connection', 'close')
        self.end_headers()
        stream = self.server.channel
        try:
            if ivf:
                self.wfile.write(FILE_HEADER)
            previous, pts = -1, 0
            while not stream.stopped.is_set():
                frame = stream.next(previous)
                if frame is None:
                    break
                if ivf:
                    self.wfile.write(IVF.pack(len(frame.packet), pts))
                self.wfile.write(frame.packet)
                previous, pts = frame.index, pts+1
        except OSError:
            return  # Player closed or stopped reading.
        except Exception:
            if not stream.stopped.is_set():
                raise


@contextmanager
def serve(channel, port):
    if port is None:
        yield None
        return
    with ThreadingHTTPServer(('127.0.0.1', port), StreamHandler) as server:
        server.channel = channel
        thread = Thread(target=server.serve_forever, args=(.05,), daemon=True, name='av1-http')
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            channel.finish()
            server.shutdown()
            thread.join()


@contextmanager
def decoder(width):
    """Request one dav1d output per input, including the very first key."""
    local = Path(sys.executable).with_name('ffmpeg')
    ffmpeg = os.environ.get('SCU200_CAMERA_FFMPEG') or (str(local) if local.is_file() else shutil.which('ffmpeg'))
    if not ffmpeg:
        raise FileNotFoundError('Install FFmpeg with libdav1d or set SCU200_CAMERA_FFMPEG')
    h = width*9//16
    # Input is BT.709 limited range. Remove the eight coded padding lines.
    vf = f'crop=1920:1080:0:0,scale={width}:{h}:flags=fast_bilinear:in_color_matrix=bt709'
    cmd = [ffmpeg, '-nostdin', '-loglevel', 'error', '-xerror',
           '-probesize', '32', '-analyzeduration', '1', '-c:v', 'libdav1d',
           '-threads', '1', '-max_frame_delay', '1', '-flags', 'low_delay',
           '-f', 'ivf', '-i', 'pipe:0', '-filter_threads', '1', '-vf', vf,
           '-fps_mode', 'passthrough', '-threads', '1', '-f', 'rawvideo',
           '-pix_fmt', 'bgr24', '-flush_packets', '1', 'pipe:1']
    pixels = np.empty((h, width, 3), np.uint8)
    pipe = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, bufsize=0)
    pts = 0

    def decode(packet):
        nonlocal pts
        header = IVF.pack(len(packet), pts)
        source = memoryview((FILE_HEADER if not pts else b'') + header + packet)
        pts += 1
        end = monotonic()+2
        target = memoryview(pixels).cast('B')
        while target:
            ready, writable, _ = select.select([pipe.stdout, pipe.stderr],
                                               [pipe.stdin] if source else [], [],
                                               max(0, end-monotonic()))
            if not ready and not writable:
                raise TimeoutError('The AV1 decoder did not return this picture within two seconds')
            if pipe.stderr in ready:
                message = pipe.stderr.read(1024).decode(errors='replace').strip()
                raise RuntimeError(message or 'The AV1 decoder exited')
            if pipe.stdout in ready:
                size = pipe.stdout.readinto(target)
                if not size:
                    raise RuntimeError('Incomplete AV1 decode')
                target = target[size:]
            if writable:
                written = pipe.stdin.write(source)
                if written:
                    source = source[written:]
        return pixels

    try:
        os.set_blocking(pipe.stdin.fileno(), False)
        yield decode
    finally:
        pipe.stdin.close()
        if pipe.poll() is None:
            pipe.terminate()
        try:
            pipe.wait(timeout=.75)
        except subprocess.TimeoutExpired:
            pipe.kill()
            pipe.wait()
        pipe.stdout.close()
        pipe.stderr.close()


def preview(picture, frame, adaptive, quality):
    """Create only the notebook display. The streaming endpoints get the original bytes."""
    height, width = picture.shape[:2]
    scale = width/960
    bar = round(62*scale)
    canvas = cv2.copyMakeBorder(picture, 0, bar, 0, 0, cv2.BORDER_CONSTANT, value=(35,26,18))
    green, white, dim = (167,225,88), (243,244,235), (194,176,149)
    def label(x, y, text, size, color):
        cv2.putText(canvas, text, (round(scale*x),height+round(scale*y)),
                    cv2.FONT_HERSHEY_SIMPLEX, scale*size, color, max(1, round(scale*1.25)), cv2.LINE_AA)
    cv2.circle(canvas, (round(23*scale),height+round(31*scale)), round(6*scale), green, -1, cv2.LINE_AA)
    label(40, 27, 'AV1   /   J31', .51, white)
    label(40, 46, ('ADAPTIVE' if adaptive else 'FIXED')+'   1080p', .39, dim)
    age = (monotonic_ns()-frame.completed)*1e-6
    for x, name, value in [
        (225, 'SENSOR FPS', f'{frame.fps:.2f}' if frame.fps else '...'),
        (388, 'AV1 Mb/s', f'{frame.mbps:.3f}' if frame.mbps else '...'),
        (540, 'HOST DECODE', f'{age:.1f} ms'),
        (715, 'FRAME', str(frame.sensor)),
        (863, 'GAPS', str(frame.gaps))]:
        label(x, 22, name, .39, dim)
        label(x, 47, value, .62, green if name=='AV1 Mb/s' else white)
    ok, jpg = cv2.imencode('.jpg', canvas, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError('Could not render the decoded preview')
    return jpg.tobytes()


def latency(samples):
    if not samples:
        return None
    p50, p95 = np.percentile(samples, [50,95])
    return {'median':round(float(p50),3), 'p95':round(float(p95),3)}


def watch(*, seconds=None, port=8766, width=960, quality=80, show=True):
    """Stream until interrupted or the selected duration ends. No recording."""
    if seconds is not None and (not math.isfinite(seconds) or seconds <= 0):
        raise ValueError('Choose a positive duration in seconds or None')
    if port is None and not show:
        raise ValueError('Enable the notebook preview or choose a local streaming port')
    if width not in (640, 960, 1280, 1920) or not 1 <= quality <= 100:
        raise ValueError('Use width 640, 960, 1280 or 1920 and JPEG quality 1–100')
    devices = list(Path('/dev').glob('scu200-codec-*'))
    if len(devices) != 1:
        raise RuntimeError(f'Expected one SCU200 codec. Found {devices}')
    from IPython.display import Image, display
    channel = Channel()
    worker = Thread(target=capture, args=(channel, devices[0]), name='cam6-capture', daemon=True)
    timings = deque(maxlen=1800)
    previous, sent, handle = -1, 0, None
    with ExitStack() as resources:
        if show:
            decode = resources.enter_context(decoder(width))
        url = resources.enter_context(serve(channel, port))
        if url:
            print(f'AV1   {url}/live.ivf    |    {url}/live.obu', flush=True)
        print('Starting J31   ·   Interrupt the cell to stop', flush=True)
        worker.start()
        try:
            deadline = None
            while True:
                frame = channel.next(previous)
                if frame is None:
                    break
                if seconds is not None:
                    if deadline is None:
                        deadline = monotonic()+seconds
                    elif monotonic() >= deadline:
                        break
                previous = frame.index
                if not show:
                    continue
                picture = decode(frame.packet)
                if frame.key and channel.latest.index > frame.index:
                    continue  # A cached anchor need not flash on the screen.
                jpg = preview(picture, frame, channel.adaptive, quality)
                image = Image(data=jpg, format='jpeg', width=width)
                if handle is None:
                    handle = display(image, display_id=True)
                elif handle:
                    handle.update(image)
                timings.append((monotonic_ns()-frame.completed)*1e-6)
                sent += 1
        except KeyboardInterrupt:
            pass
        finally:
            channel.finish()
            worker.join(timeout=4)
            if worker.is_alive():
                raise TimeoutError('Camera did not stop after draining pending requests')
            if channel.error:
                raise channel.error
    n = channel.count
    duration = (channel.last_tick-channel.start_tick)/TICKS if n else 0
    stats = dict(profile=('adaptive' if channel.adaptive else 'fixed') if n else None,
                 frames=n, keys=channel.keys, missing_ids=channel.gaps, previews=sent,
                 camera_fps=round((n-1)/duration,3) if duration else None,
                 mbps_at_30fps=round(channel.total_bytes*240e-6/n,4) if n else None,
                 packet_ready_ms=latency(channel.extract_ms), display_submit_ms=latency(timings))
    print(f"Stopped   ·   {n} frames   ·   {stats['camera_fps']} fps   ·   "
          f"{stats['mbps_at_30fps']} Mb/s at 30 fps   ·   {channel.gaps} missing IDs")
    if channel.extract_ms:
        print(f"Native AV1 ready   ·   median {stats['packet_ready_ms']['median']:.3f} ms after DMA completion")
    if timings:
        timing = stats['display_submit_ms']
        print(f"{sent} previews   ·   DMA completion to notebook submission   ·   "
              f"median {timing['median']:.2f} ms   ·   p95 {timing['p95']:.2f} ms")
    return stats
