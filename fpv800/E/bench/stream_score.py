"""Bounded decoded-pixel storage for C.bench.evaluate.long_run.

Import decode_memmap and measure_stream together. The callback name is
kept for compatibility. No decoded or held YUV files are created. On Linux
libvmaf writes its small JSON log into an anonymous in-memory file.
"""
from bisect import bisect_right
from contextlib import contextmanager, ExitStack
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
for var in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[var] = '1'
from C.bench.evaluate import BASE, SIZE, np, jread

DECS = ('libdav1d', 'libaom-av1')
BLANK = bytes([16])*2073600 + bytes([128])*1036800
RAW = ['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


@contextmanager
def _process(cmd, **opts):
    """Kill pipe owners on any early exit, including failed validation."""
    proc = subprocess.Popen(cmd, **opts)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        for pipe in (proc.stdout, proc.stdin):
            if pipe is not None and not pipe.closed:
                pipe.close()


def _wait(proc):
    ret = proc.wait()
    if ret:
        raise subprocess.CalledProcessError(ret, proc.args)


class _Pictures:
    """Only long_run's mutable 11-tick task slice is retained."""
    def __init__(self, d, w, h, n):
        self.stream = Path(d)/'stream.obu'
        self.vf = f'crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1'
        self.n = n
        self.cache_key = None
        self.window = ()
        self.rec = None
        self.digests = None

    def __len__(self):
        return self.n

    def __getitem__(self, tick_slice):
        require(tuple(tick_slice) == self.window, 'request the midpoint slice of the current timeline')
        return self.rec

    def _decoder(self, lib):
        args = [*BASE,'-c:v',lib,'-f','obu','-i',self.stream,'-vf',self.vf,
                '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
        return _process(args, stdout=subprocess.PIPE)

    def measure(self, src, ix):
        src = Path(src).resolve()
        ix = tuple(ix)
        key = src, ix
        if key == self.cache_key:
            return self.metrics
        require(len(ix) and src.stat().st_size == len(ix)*SIZE, 'unexpected source timeline')
        require(-1 <= ix[0] and ix[-1] < self.n and
                all(a <= b for a,b in zip(ix,ix[1:])), 'expected ordered holds and forward skips')
        mid = len(ix)//2
        self.window = ix[mid:mid+11]
        self.rec = np.empty((len(self.window),SIZE),np.uint8)
        # The first pass validates scaled frames and computes held metrics in
        # one traversal. A changed deadline schedule needs only dav1d again.
        libs = DECS if self.digests is None else DECS[:1]
        sinks = [hashlib.sha256() for _ in libs]
        frames = [bytearray(SIZE) for _ in libs]
        with ExitStack() as stack:
            log = stack.enter_context(os.fdopen(os.memfd_create('fpv-vmaf'), 'w+b'))
            fd = log.fileno()
            cmd = [*BASE,*RAW,'pipe:0','-threads','1',*RAW,src,
                   '-filter_complex_threads','1','-filter_complex',
                   '[0:v][1:v]libvmaf=model=version=vmaf_v0.6.1:n_threads=1:log_fmt=json:'
                   f'log_path=/proc/self/fd/{fd}:shortest=1:repeatlast=0:feature=name=float_ssim',
                   '-threads','1','-f','null','-']
            meter = stack.enter_context(_process(cmd, stdin=subprocess.PIPE, pass_fds=(fd,)))
            decoders = [stack.enter_context(self._decoder(lib)) for lib in libs]
            tick = 0
            for j in range(-1,self.n):
                if j < 0:
                    presented = BLANK
                else:
                    for lib, proc, out, sha in zip(libs,decoders,frames,sinks):
                        require(proc.stdout.readinto(out) == SIZE, (self.stream,lib,j,'short decode'))
                        sha.update(out)
                    if len(frames) == 2:
                        require(frames[0] == frames[1], (self.stream,j,'decoder mismatch'))
                    presented = frames[0]
                # An early blank, a held picture and an unused picture all
                # leave the decoder validation sequence unchanged.
                while tick < len(ix) and ix[tick] == j:
                    if mid <= tick < mid+len(self.window):
                        self.rec[tick-mid] = np.frombuffer(presented,np.uint8)
                    require(meter.stdin.write(presented) == SIZE, 'short metric write')
                    tick += 1
            require(tick == len(ix), 'timeline incomplete')
            meter.stdin.close()
            for lib, proc in zip(libs,decoders):
                require(not proc.stdout.read(1), (self.stream,lib,'excess pictures'))
                _wait(proc)
            checks = [s.hexdigest() for s in sinks]
            if self.digests is None:
                require(checks[0] == checks[1], 'decoder digest mismatch')
                self.digests = checks
            else:
                require(checks[0] == self.digests[0], 'dav1d replay mismatch')
            _wait(meter)
            log.seek(0)
            data = json.load(log)['frames']
        require(len(data) == len(ix) and all(row['frameNum'] == j for j,row in enumerate(data)),
                'incomplete VMAF log')
        self.metrics = [[row['metrics'][k] if j>=0 else 0. for j,row in zip(ix,data)]
                        for k in ('vmaf','float_ssim')]
        self.cache_key = key
        return self.metrics


def decode_memmap(tmp, d, w, h, n):
    """Match the existing callback signature and return both scaled digests."""
    meta = jread(Path(d)/'encode.json')
    indices = meta['source_frames']
    require(len(indices) == n and all(a < b for a,b in zip(indices,indices[1:])),
            'invalid selection')
    held = [bisect_right(indices,k)-1 for k in range(meta['timeline'])]
    pictures = _Pictures(d,w,h,n)
    pictures.measure(meta['source'],held)
    return pictures,pictures.digests


def measure_stream(tmp, src, dec, pics, ix):
    """Report VMAF and float_ssim for every tick in the requested schedule."""
    return pics.measure(src,ix)


def selftest(d):
    """Run long_run on temporary links to a scored scene. Compare exact bytes."""
    import tempfile
    import resource
    from time import monotonic
    from C.bench.evaluate import long_run
    start = monotonic()
    d = Path(d).resolve()
    with tempfile.TemporaryDirectory() as folder:
        t = Path(folder)
        for name in ('stream.csv','stream.obu','encode.json'):
            (t/name).symlink_to(d/name)
        print(long_run(t,decode_memmap,measure_stream),flush=True)
        for name in ('score.json','scores.json'):
            actual = (t/name).read_bytes()
            require(actual == (d/name).read_bytes(), f'{name} differs')
            print(name,hashlib.sha256(actual).hexdigest(),'identical',flush=True)
    print(f'{monotonic()-start:.2f} seconds, parent peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024:.1f} MiB')

def test_holds():
    """Compare skipped and held schedules against the prior in-memory callbacks."""
    import csv
    import tempfile
    from D.bench.paired_score import decode_ram, measure_stream as baseline
    d = ROOT/'evidence/boardE-full/E-480p30/03'
    src = ROOT/'work/03-1080p30-30.i420'
    selected = [2,4,5,8,10,14,15,18,19,20,21,22,23,25,27,28,29]
    n = len(selected)
    with tempfile.TemporaryDirectory() as folder:
        t = Path(folder)
        with (d/'stream.csv').open() as f:
            sizes = [int(row['bytes']) for row in csv.DictReader(f)]
        with (d/'stream.obu').open('rb') as f:
            (t/'stream.obu').write_bytes(f.read(sum(sizes[:n])))
        (t/'encode.json').write_text(json.dumps(dict(source=str(src),timeline=30,source_frames=selected)))
        old, old_hashes = decode_ram(t,t,854,480,n)
        held = [bisect_right(selected,k)-1 for k in range(30)]
        # Delay the first visible picture into the task window, then skip
        # forward, hold repeats and never display the final two pictures.
        delayed = [-1]*16 + [0,2,2,3,8,8,8,11,11,11,12,13,14,14]
        expected = [baseline(t,src,None,old,ix) for ix in (held,delayed)]
        (t/'m.json').unlink()
        streamed, digests = decode_memmap(t,t,854,480,n)
        require(digests == old_hashes, 'validation failed for skipped timeline')
        for ix,ref in zip((held,delayed),expected):
            actual = measure_stream(t,src,None,streamed,ix)
            require(actual == ref,'per-tick VMAF/SSIM mismatch')
            sample = ix[15:26]
            batch = streamed[sample]
            for k,pic in enumerate(sample):
                require(batch[k].tobytes() == (BLANK if pic<0 else old[pic].tobytes()),
                        'midpoint vision input mismatch')
        require(sorted(f.name for f in t.iterdir()) == ['encode.json','stream.obu'],
                'temporary metrics or decoded file left by stream scorer')
    print('PASS both digests, holds, blanks, skips, metric arrays and midpoint pixels')


if __name__ == '__main__':
    if sys.argv[1:] == ['--test-holds']:
        test_holds()
    else:
        selftest(sys.argv[1] if len(sys.argv)>1 else ROOT/'evidence/boardE-full/E-480p30/03')
