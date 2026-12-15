"""Loopback AV2 transport and optional independent AVM preview for J31."""
from collections import deque
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import select
import socket
import subprocess
from threading import Condition, Thread
from time import monotonic, monotonic_ns

from av2_benchmark import decoder, latency
from cam7 import FRAME, TICKS, VISIBLE_BYTES, camera, ivf_header


class Stream:
    """Bound the history for every consumer. After overrun resume on a new key."""
    def __init__(self, depth=8):
        self.history = deque(maxlen=depth)
        self.lock = Condition()
        self.closed = False
        self.count = 0

    def publish(self, frame):
        with self.lock:
            self.history.append(frame)
            self.count += 1
            self.lock.notify_all()

    def finish(self):
        with self.lock:
            self.closed = True
            self.lock.notify_all()

    def pictures(self):
        index = None
        while True:
            with self.lock:
                while True:
                    base = self.count - len(self.history)
                    if index is None or index < base:
                        index = next((i for i in range(self.count-1, base-1, -1)
                                      if self.history[i-base].key), None)
                    if index is not None and index < self.count:
                        frame = self.history[index-base]
                        index += 1
                        break
                    if self.closed:
                        return
                    self.lock.wait()
            yield frame


def ivf_frame(f, index):
    return FRAME.pack(len(f.packet), index) + f.packet


class Handler(BaseHTTPRequestHandler):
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
        self.send_header('Content-Type', 'video/x-ivf' if ivf else 'application/octet-stream')
        self.send_header('Cache-Control', 'no-store, no-transform')
        self.send_header('Connection', 'close')
        self.end_headers()
        try:
            if ivf:
                self.wfile.write(ivf_header())
            for i, frame in enumerate(self.server.stream.pictures()):
                self.wfile.write(ivf_frame(frame, i) if ivf else frame.packet)
        except OSError:
            return


@contextmanager
def serve(stream, port):
    with ThreadingHTTPServer(('127.0.0.1', port), Handler) as server:
        server.stream = stream
        worker = Thread(target=server.serve_forever, args=(.05,), daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            stream.finish()
            server.shutdown()
            worker.join()


def decode(stream, binary):
    """The fixed subset has one visible output per temporal unit, in order."""
    cmd = ['stdbuf', '-o0', binary, '--i420', '--output-bit-depth=8', '-o', '-', '-']
    # Let a notebook interrupt stop capture and drain the remaining pairs.
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          start_new_session=True) as child:
        try:
            child.stdin.write(ivf_header())
            for i, frame in enumerate(stream.pictures()):
                child.stdin.write(ivf_frame(frame, i))
                child.stdin.flush()
                picture = bytearray()
                deadline = monotonic()+3
                while len(picture) < VISIBLE_BYTES:
                    if not select.select([child.stdout], [], [], max(0, deadline-monotonic()))[0]:
                        raise TimeoutError('AVM preview stalled')
                    block = os.read(child.stdout.fileno(), VISIBLE_BYTES-len(picture))
                    if not block:
                        raise RuntimeError(f'AVM preview ended at sensor ID {frame.sensor_id}')
                    picture.extend(block)
                yield frame, picture
            child.stdin.close()
            if child.stdout.read(1) or child.wait(timeout=3):
                raise RuntimeError('AVM reported extra decoded data or a decode error')
        finally:
            if child.poll() is None:
                child.kill()


def preview(stream, binary, stats):
    """The decoder and rendering run independently of capture and HTTP clients."""
    try:
        import cv2
        from IPython.display import Image, display
        from live_quality import comparison_pixels
        handle = None
        start = None
        samples = deque(maxlen=1800)
        for frame, raw in decode(stream, binary):
            if start is None:
                start = frame.completed_ns
            _, view = comparison_pixels(raw, raw, planar_input=True)
            ok, jpg = cv2.imencode('.jpg', view)
            if not ok:
                raise RuntimeError('Preview JPEG failed')
            image = Image(data=jpg.tobytes(), format='jpeg')
            if handle is None:
                handle = display(image, display_id=True)
            else:
                handle.update(image)
            sent = monotonic_ns()
            samples.append((sent-frame.completed_ns)*1e-6)
            stats['previews'] += 1
            stats['preview_fps'] = stats['previews']*1e9/(sent-start)
        if samples:
            stats['dma_to_display_submit_ms'] = latency(samples)
    except Exception as exc:
        stats['preview_error'] = str(exc)


def watch(*, port=8767, frames=None, show=True, device=None):
    """Run until the specified count or an interrupt. Retain no raw recording."""
    stream = Stream()
    stats = dict(previews=0)
    timings = deque(maxlen=1800)
    cycles = deque(maxlen=1800)
    first, last = None, None
    total = peak = keys = 0
    viewer = Thread(target=preview, args=(stream, decoder(), stats), daemon=True) if show else None
    with serve(stream, port) as url:
        print(f'J31 AV2    {url}/live.ivf    {url}/live.obu', flush=True)
        if viewer:
            viewer.start()
        try:
            for frame in camera(2**32 if frames is None else frames, paired=False, device=device):
                stream.publish(frame)
                if first is None:
                    first = frame
                last = frame
                timings.append((frame.packet_ns-frame.completed_ns)*1e-6)
                cycles.append((frame.first_cycles, frame.last_cycles))
                total += len(frame.packet)
                peak = max(peak, len(frame.packet))
                keys += int(frame.key)
        except KeyboardInterrupt:
            pass
        finally:
            stream.finish()
            if viewer:
                viewer.join(timeout=5)
                if viewer.is_alive():
                    raise TimeoutError('AVM preview failed to stop')
    count = stream.count
    if count:
        stats.update(frames=count, keyframes=keys, native_bytes=total, peak_bytes=peak,
                     mbps_at_30fps=total*240e-6/count, dma_to_packet_ms=latency(timings),
                     first_word_to_first_entropy_ms=latency(a*1000/TICKS for a, _ in cycles),
                     first_word_to_last_entropy_ms=latency(b*1000/TICKS for _, b in cycles),
                     sensor_fps=(count-1)*TICKS/(last.ticks-first.ticks) if count > 1 else None,
                     missing_ids=last.sensor_id-first.sensor_id+1-count)
        if viewer:
            stats['preview_skipped'] = count-stats['previews']
    return stats
