"""Render a split-screen MP4 from one saved, matched camera capture."""
import argparse
from collections import deque
from fractions import Fraction
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from live_paired_av1 import FRAME_BYTES, IVF_FRAME, IVF_HEADER, WIDTH, CODED_HEIGHT, visible_i420
from live_quality import comparison_canvas
from rolling_vmaf import WINDOW_FRAMES, YUV420_BYTES, find_vmaf, score_window


def ivf_packets(path):
    packets = []
    with path.open('rb') as source:
        magic, version, header_size, codec, width, height, hz, scale, count, _ = (
            IVF_HEADER.unpack(source.read(IVF_HEADER.size))
        )
        if ((magic, version, header_size, codec, width, height) !=
                (b'DKIF', 0, IVF_HEADER.size, b'AV01', WIDTH, CODED_HEIGHT)
                or not hz or not scale or not count):
            raise ValueError('Unsupported IVF header for paired export')
        file_size = path.stat().st_size
        for _ in range(count):
            header = source.read(IVF_FRAME.size)
            if len(header) != IVF_FRAME.size:
                raise ValueError('Truncated IVF packet header')
            size, pts = IVF_FRAME.unpack(header)
            if not size or source.tell() + size > file_size or (packets and pts <= packets[-1][1]):
                raise ValueError('Invalid IVF packet length or timestamp')
            packets.append((size, pts))
            source.seek(size, os.SEEK_CUR)
        if source.read(1):
            raise ValueError('IVF contains data beyond the declared packet count')
    return packets, Fraction(scale, hz)


def ffmpeg_command(directory):
    local = Path(sys.executable).with_name('ffmpeg')
    executable = os.environ.get('SCU200_CAMERA_FFMPEG') or (
        str(local) if os.access(local, os.X_OK) else shutil.which('ffmpeg')
    )
    if executable:
        return [executable]
    return ['docker', 'run', '--rm', '-i', '--init', '--network', 'none',
            '--user', f'{os.getuid()}:{os.getgid()}',
            '--mount', f'type=bind,src={directory},dst=/recording',
            '--workdir', '/recording', '--entrypoint', 'ffmpeg', 'scu200-fpga:2026.2']


def save_split_screen(directory, *, measure_vmaf=False):
    import cv2

    root = Path(directory).resolve()
    ivf = root / 'camera-fpga-av1.ivf'
    reference = root / 'reference.i420'
    target = root / 'camera-split-screen.mp4'
    if target.exists():
        raise FileExistsError(target)
    packets, time_base = ivf_packets(ivf)
    if reference.stat().st_size != len(packets) * FRAME_BYTES:
        raise ValueError('Raw camera recording and IVF frame counts differ')
    manifest_path = root / 'manifest.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    rows = manifest.get('frames') if manifest.get('schema_version') == 2 else None
    if rows is not None and (len(rows) != len(packets) or any(
            (row['av1_packet_bytes'], row['pts'], row['reference_offset']) != (size, pts, i * FRAME_BYTES)
            for i, (row, (size, pts)) in enumerate(zip(rows, packets)))):
        raise ValueError('Manifest does not match paired recording')
    counters = manifest.get('counters', {})
    first_pts = packets[0][1]
    span = (packets[-1][1] - first_pts) * time_base
    fps = ((len(packets) - 1) / span).limit_denominator(1001) if span else Fraction(30)
    command = ffmpeg_command(root) + ['-nostdin', '-hide_banner', '-v', 'error', '-xerror']
    decode = command + ['-c:v', 'libdav1d', '-threads', '4', '-i', ivf.name,
                        '-vf', 'crop=1920:1080:0:0', '-fps_mode', 'passthrough',
                        '-pix_fmt', 'yuv420p', '-f', 'rawvideo', 'pipe:1']
    vmaf_binary = find_vmaf() if measure_vmaf else None
    cv2.setNumThreads(1)
    window = deque(maxlen=WINDOW_FRAMES)
    score = None
    av1_bytes = 0

    with TemporaryDirectory(prefix='.split-screen-', dir=root) as staging:
        temp = Path(staging) / target.name
        with (reference.open('rb') as raw_source,
              (root / 'split-screen-decode.log').open('wb') as decode_log,
              (root / 'split-screen-encode.log').open('wb') as encode_log):
            decoder = subprocess.Popen(decode, cwd=root, stdout=subprocess.PIPE, stderr=decode_log)
            encoder = None
            try:
                for index, (size, pts) in enumerate(packets):
                    raw = visible_i420(raw_source.read(FRAME_BYTES))
                    decoded = decoder.stdout.read(YUV420_BYTES)
                    if len(raw) != YUV420_BYTES or len(decoded) != YUV420_BYTES:
                        raise RuntimeError(f'Missing paired frame {index + 1}')
                    if vmaf_binary:
                        window.append((raw, decoded))
                        if len(window) == WINDOW_FRAMES and index % WINDOW_FRAMES == WINDOW_FRAMES - 1:
                            score = score_window(vmaf_binary, tuple(window), planar_input=True)
                    if index:
                        av1_bytes += size
                    elapsed = float((pts - first_pts) * time_base)
                    capture_fps = index / elapsed if elapsed else 0
                    raw_rate = FRAME_BYTES * capture_fps / 1e6
                    encoded_rate = av1_bytes / elapsed / 1e6 if elapsed else 0
                    rates = dict(raw_mb_s=raw_rate, pcie_mb_s=raw_rate + encoded_rate,
                                 av1_mbps=encoded_rate * 8)
                    identity = f' | Sensor {rows[index]["frame_id"]}' if rows else ''
                    drops = (f' | Run drops {counters["capture_drops"]} capture / '
                             f'{counters["preview_drops"]} preview'
                             if 'capture_drops' in counters and 'preview_drops' in counters else '')
                    timing = '' if rows else ' (nominal timing)'
                    header = (f'Pair {index + 1}/{len(packets)}{identity} | {elapsed:.3f} s | '
                              f'{capture_fps:.2f} paired fps{timing} | {rates["pcie_mb_s"]:.2f} MB/s PCIe | '
                              f'{rates["av1_mbps"]:.2f} Mb/s FPGA AV1{drops}')
                    canvas = comparison_canvas(raw, decoded, rates, score, measure_vmaf,
                                               planar_input=True, capture_header=header)
                    if encoder is None:
                        height, width = canvas.shape[:2]
                        encode = command + [
                            '-f', 'rawvideo', '-pixel_format', 'bgr24', '-video_size', f'{width}x{height}',
                            '-framerate', str(fps), '-i', 'pipe:0', '-c:v', 'libx264', '-preset', 'fast',
                            '-crf', '18', '-threads', '4', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
                            '-metadata', 'title=SCU200 paired FPGA AV1 comparison', str(temp.relative_to(root)),
                        ]
                        encoder = subprocess.Popen(encode, cwd=root, stdin=subprocess.PIPE, stderr=encode_log)
                    encoder.stdin.write(canvas.tobytes())
                if decoder.stdout.read(1) or decoder.wait(timeout=30):
                    raise RuntimeError('AV1 decoder disagreed with IVF frame count; see split-screen-decode.log')
                encoder.stdin.close()
                if encoder.wait(timeout=60):
                    raise RuntimeError('MP4 encoder failed; see split-screen-encode.log')
            except BrokenPipeError as exc:
                raise RuntimeError('MP4 encoder stopped early; see split-screen-encode.log') from exc
            finally:
                for process in (decoder, encoder):
                    if process is not None:
                        if process.poll() is None:
                            process.kill()
                            process.wait()
                        for pipe in (process.stdin, process.stdout):
                            if pipe is not None and not pipe.closed:
                                try:
                                    pipe.close()
                                except BrokenPipeError:
                                    pass
        # Publish the completed output, rejecting concurrent exports.
        os.link(temp, target)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--vmaf', action='store_true')
    args = parser.parse_args()
    print(save_split_screen(args.directory, measure_vmaf=args.vmaf))
