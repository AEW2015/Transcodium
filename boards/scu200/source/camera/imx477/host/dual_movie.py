"""Buffer native cam8 packets during capture and render every pair after capture."""
from contextlib import contextmanager
import os
from pathlib import Path
from select import select
import subprocess
from tempfile import TemporaryDirectory

from av2_benchmark import decoder, ffmpeg
from cam7 import FILE, FRAME, VISIBLE_BYTES
from dual_monitor_view import compact_panel


@contextmanager
def _process(name, command, *, encode=False):
    # Each decoder reads a complete IVF and can run ahead by at most one
    # pipe buffer. No process waits for its input while blocking its output.
    with subprocess.Popen(command, bufsize=0, start_new_session=True,
                          stdin=subprocess.PIPE if encode else subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL if encode else subprocess.PIPE) as child:
        try:
            pipe = child.stdin if encode else child.stdout
            os.set_blocking(pipe.fileno(), False)
            yield pipe
            if encode:
                pipe.close()
            elif not select([pipe], [], [], 15)[0] or pipe.read(1) != b'':
                raise RuntimeError(f'Unexpected output after last {name} frame')
            if child.wait(timeout=30):
                raise RuntimeError(f'{name} failed with exit code {child.returncode}')
        finally:
            if child.poll() is None:
                child.kill()


def _transfer(pipe, buffer, index, *, write=False):
    view = memoryview(buffer).cast('B')
    while view:
        readable, writable, _ = select([] if write else [pipe], [pipe] if write else [], [], 15)
        if not (readable or writable):
            raise TimeoutError(f'Movie pipeline stalled at frame {index}')
        size = pipe.write(view) if write else pipe.readinto(view)
        if not size:
            raise RuntimeError(f'Movie pipeline ended at frame {index}')
        view = view[size:]


def _export(work, rows):
    streams = work/'AV01.ivf', work/'AV02.ivf'
    for k, path in enumerate(streams):
        with path.open('xb') as out:
            out.write(FILE.pack(b'DKIF', 0, FILE.size, path.stem.encode(), 1920, 1088, 30, 1, len(rows), 0))
            for index, row in enumerate(rows):
                out.write(FRAME.pack(len(row[k]), index))
                out.write(row[k])

    movie = work/'preview.mp4'
    base = [ffmpeg(), '-nostdin', '-v', 'error', '-xerror', '-filter_threads', '1']
    av1 = base + ['-c:v', 'libdav1d', '-threads', '2', '-i', streams[0], '-vf', 'crop=1920:1080:0:0',
                  '-fps_mode', 'passthrough', '-pix_fmt', 'yuv420p', '-f', 'rawvideo', 'pipe:1']
    av2 = [decoder(), '--i420', '--output-bit-depth=8', '--threads=2', '-o', '-', streams[1]]
    encode = base + ['-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', '1280x478', '-framerate', '30',
                     '-i', 'pipe:0', '-vf', 'scale=out_color_matrix=bt709', '-colorspace', 'bt709',
                     '-c:v', 'libx264', '-threads', '4', '-preset', 'veryfast', '-crf', '18',
                     '-pix_fmt', 'yuv420p', '-movflags', '+faststart', movie]
    with (_process('AV1', av1) as left, _process('AV2', av2) as right,
          _process('MP4', encode, encode=True) as sink):
        a, b = bytearray(VISIBLE_BYTES), bytearray(VISIBLE_BYTES)
        for i, (_, _, values) in enumerate(rows):
            _transfer(left, a, i)
            _transfer(right, b, i)
            canvas = compact_panel(a, b, **values, status='REPLAY', raw=True)
            if canvas.shape != (478, 1280, 3) or canvas.dtype != 'uint8':
                raise ValueError('Expected a 1280x478 BGR preview')
            _transfer(sink, canvas, i, write=True)

    # Decode the published format to check the exact count without requiring ffprobe.
    check = base + ['-threads', '4', '-i', movie, '-fps_mode', 'passthrough', '-progress', 'pipe:1',
                    '-nostats', '-f', 'null', '-']
    progress = subprocess.check_output(check, text=True, timeout=30+len(rows)/10)
    fields = dict(line.split('=', 1) for line in progress.splitlines() if '=' in line)
    if fields.get('progress') != 'end' or int(fields.get('frame', 0)) != len(rows):
        raise RuntimeError('MP4 frame count differs from capture')
    return movie


class PairedMovie:
    """A single finite session. Never retain camera raw or decoded frames."""
    def __init__(self, output: Path):
        self.output = Path(output)
        self.rows = []
        self.active = False

    def __enter__(self):
        if self.output.suffix.lower() != '.mp4':
            raise ValueError('Expected an .mp4 output file')
        self.output.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(self.output):
            raise FileExistsError(self.output)
        self.active = True
        return self

    def __exit__(self, *exc):
        self.active = False
        self.rows.clear()

    def add(self, pair, values):
        if not self.active:
            raise RuntimeError('Movie capture is closed')
        meta = {k: values[k] for k in ('sensor_id', 'fps', 'mbps', 'vmaf', 'lag', 'peak_30_mbps',
                                        'sampled', 'score_error', 'profile') if k in values}
        meta['keys'] = (values['keys'][-1],)
        if meta['sensor_id'] != pair.sensor_id or (self.rows and
                pair.sensor_id != self.rows[-1][2]['sensor_id']+1):
            raise ValueError('Misaligned movie pair')
        self.rows.append((bytes(pair.av1.packet), bytes(pair.av2.packet), meta))

    def finish(self, expected_count):
        if not self.active or not self.rows or len(self.rows) != expected_count:
            raise ValueError('Expected every captured pair exactly once')
        self.active = False
        with TemporaryDirectory(dir=self.output.parent, prefix='.paired-') as work:
            movie = _export(Path(work), self.rows)
            # A hard link publishes the complete file atomically and fails
            # if another task created the destination while encoding.
            os.link(movie, self.output)
        return self.output
