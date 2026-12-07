"""Submit a compressed HEVC or ProRes playlist and capture codec completions."""
import argparse
from collections import deque
import csv
import ctypes as ct
import errno
import fcntl
import hashlib
import json
import mmap
import os
from pathlib import Path
import time


class Info(ct.Structure):
    _fields_ = [(field, ct.c_uint32) for field in ('signature', 'capacity', 'queue_depth', 'reserved')]


class Limits(ct.Structure):
    _fields_ = [('input_capacity', ct.c_uint32), ('output_capacity', ct.c_uint32)]


class Job(ct.Structure):
    _fields_ = ([(field, ct.c_uint64) for field in ('input', 'output', 'pts', 'result_pts', 'cycles')]
                + [(field, ct.c_uint32) for field in ('input_bytes', 'output_capacity', 'tag', 'result_tag',
                                                      'output_bytes', 'flags', 'status', 'error_code')])


def ioctl_number(direction, number, structure=None):
    # Linux's asm-generic _IOC layout, including the SCU200 x86-64 bench.
    size = ct.sizeof(structure) if structure else 0
    return (direction << 30) | (size << 16) | (ord('V') << 8) | number


class Codec:
    def __init__(self, descriptor):
        self.fd = descriptor
        info = self.transfer(ioctl_number(2, 0x50, Info), Info())
        signatures = {0x53435002: 1, 0x53435003: 2}
        if (info.signature not in signatures or signatures[info.signature] != info.queue_depth
                or not info.capacity or info.capacity % 32):
            raise ValueError('unexpected SCU200 codec ABI')
        self.signature = info.signature
        self.queue_depth = info.queue_depth
        self.capacity = info.capacity
        self.input_capacity = self.capacity
        try:
            limits = self.transfer(ioctl_number(2, 0x55, Limits), Limits())
        except OSError as error:
            if error.errno != errno.ENOTTY:
                raise
        else:
            if (limits.output_capacity != self.capacity or not limits.input_capacity
                    or limits.input_capacity % 32 or limits.input_capacity > 4 * 1024 * 1024):
                raise ValueError('unexpected SCU200 codec limits')
            self.input_capacity = limits.input_capacity
        self.input_format = 0
        try:
            input_format = self.transfer(ioctl_number(2, 0x56, ct.c_uint32), ct.c_uint32())
        except OSError as error:
            if error.errno != errno.ENOTTY:
                raise
        else:
            self.input_format = input_format.value
        self.input = ct.create_string_buffer(self.input_capacity)
        self.output = ct.create_string_buffer(self.capacity)

    def load_packet(self, packet):
        if not 0 < len(packet) <= self.input_capacity:
            raise ValueError('compressed picture exceeds the SCU200 input capacity')
        ct.memmove(self.input, packet, len(packet))

    def transfer(self, operation, data):
        buffer = bytearray(data)
        fcntl.ioctl(self.fd, operation, buffer, True)
        return type(data).from_buffer_copy(buffer)

    def reset(self):
        fcntl.ioctl(self.fd, ioctl_number(0, 0x51))

    def payload(self, job):
        valid = (job.status & 7) == 2 and not job.error_code and 0 < job.output_bytes <= self.capacity
        return ct.string_at(self.output, job.output_bytes) if valid else b''

    def submit(self, packet, tag, pts):
        self.load_packet(packet)
        job = Job(input=ct.addressof(self.input), output=ct.addressof(self.output), pts=pts,
                  input_bytes=len(packet), output_capacity=self.capacity, tag=tag)
        start = time.monotonic_ns()
        result = self.transfer(ioctl_number(3, 0x52, Job), job)
        return start, time.monotonic_ns(), result, self.payload(result)

    def enqueue(self, packet, tag, pts):
        self.load_packet(packet)
        job = Job(input=ct.addressof(self.input), pts=pts, input_bytes=len(packet),
                  output_capacity=self.capacity, tag=tag)
        start = time.monotonic_ns()
        try:
            self.transfer(ioctl_number(1, 0x53, Job), job)
        except BlockingIOError:
            return None
        return start

    def reap(self):
        job = Job(output=ct.addressof(self.output), output_capacity=self.capacity)
        try:
            result = self.transfer(ioctl_number(3, 0x54, Job), job)
        except BlockingIOError:
            return None
        return time.monotonic_ns(), result, self.payload(result)


def validate_input(manifest, data, capacity):
    input_codec = manifest.get('input_codec', 'hevc')
    if input_codec not in ('hevc', 'prores'):
        raise ValueError(f'unsupported compressed input codec {input_codec!r}')
    if manifest['time_base'] != [1, 30] or hashlib.sha256(data).hexdigest() != manifest['input_sha256']:
        raise ValueError('compressed input hash or time base differs from the manifest')
    units = manifest['access_units']
    if not units:
        raise ValueError('the playlist must contain at least one picture')
    if input_codec == 'hevc' and not any(kind in (19, 20) for kind in units[0]['nal_types']):
        raise ValueError('the HEVC playlist must start with a closed IDR')
    if [row['pts'] for row in units] != list(range(len(units))):
        raise ValueError('the playlist requires contiguous display-order PTS at 30 FPS')
    offset = 0
    for unit in units:
        size = unit['size']
        if unit['offset'] != offset or not 0 < size <= capacity or offset + size > len(data):
            raise ValueError(f'invalid access unit at PTS {unit["pts"]}')
        if input_codec == 'prores':
            icpf = data[offset:offset + 8]
            if size < 8 or icpf[4:] != b'icpf' or int.from_bytes(icpf[:4], 'big') != size:
                raise ValueError(f'invalid ProRes picture header at PTS {unit["pts"]}')
        offset += size
    if offset != len(data):
        raise ValueError('access units do not cover the supplied input')
    return units


def frame_source(units, data, tag):
    source_index = tag % len(units)
    unit = units[source_index]
    return source_index, data[unit['offset']:unit['offset'] + unit['size']]


def serial_results(codec, units, data, frames, first_pts, start, pace_fps):
    for tag in range(frames):
        deadline = start + tag * 1_000_000_000 // pace_fps if pace_fps else 0
        remaining = deadline - time.monotonic_ns()
        if remaining > 0:
            time.sleep(remaining / 1_000_000_000)
        source_index, packet = frame_source(units, data, tag)
        submitted, completed, result, payload = codec.submit(packet, tag, first_pts + tag)
        yield tag, source_index, deadline, len(packet), submitted, completed, result, payload


def queued_results(codec, units, data, frames, first_pts, start, pace_fps):
    pending = deque()
    next_tag = 0
    poll_ns = 200_000
    last_progress = start
    while next_tag < frames or pending:
        if next_tag < frames and len(pending) < codec.queue_depth:
            deadline = start + next_tag * 1_000_000_000 // pace_fps if pace_fps else 0
            if deadline <= time.monotonic_ns():
                source_index, packet = frame_source(units, data, next_tag)
                submitted = codec.enqueue(packet, next_tag, first_pts + next_tag)
                if submitted is not None:
                    pending.append((next_tag, source_index, deadline, len(packet), submitted))
                    next_tag += 1
                    last_progress = time.monotonic_ns()
                    continue
            elif not pending:
                time.sleep(max(0, deadline - time.monotonic_ns()) / 1_000_000_000)
                last_progress = time.monotonic_ns()
                continue

        if pending and (completed := codec.reap()) is not None:
            last_progress = time.monotonic_ns()
            yield (*pending.popleft(), *completed)
            continue
        if time.monotonic_ns() - last_progress > 3_000_000_000:
            raise TimeoutError('SCU200 queue did not make progress for three seconds')
        time.sleep(poll_ns / 1_000_000_000)


def capture(codec, manifest, data, out, frames, first_pts, paced, pace_fps=30):
    input_codec = manifest.get('input_codec', 'hevc')
    expected_format = {'hevc': 0x00000000, 'prores': 0x66706369}.get(input_codec)
    if codec.input_format != expected_format:
        raise ValueError(f'SCU200 image input format {codec.input_format:#x} differs from requested {input_codec}')
    units = validate_input(manifest, data, codec.input_capacity)
    frames = len(units) if frames is None else frames
    if not 0 < frames <= 2**32 or not 0 <= first_pts <= 2**64 - frames:
        raise ValueError('capture does not fit the hardware tag and PTS fields')
    if paced and not 1 <= pace_fps <= 1_000_000_000:
        raise ValueError('pace-fps must give deadlines at least one nanosecond apart')
    out.mkdir(parents=True, exist_ok=False)
    codec.reset()
    with (out / 'capture.obu').open('wb') as stream, (out / 'packets.csv').open('w', newline='') as log:
        rows = csv.writer(log)
        rows.writerow(('tag', 'pts', 'source_index', 'deadline_ns', 'submit_ns', 'complete_ns',
                       'input_bytes', 'output_bytes', 'result_tag', 'result_pts', 'flags',
                       'status', 'error_code', 'job_cycles'))
        cpu_start = time.process_time_ns()
        start = time.monotonic_ns()
        results = queued_results if codec.queue_depth > 1 else serial_results
        for tag, source_index, deadline, input_bytes, submitted, completed, result, payload in results(
                codec, units, data, frames, first_pts, start, pace_fps if paced else None):
            pts = first_pts + tag
            rows.writerow((tag, pts, source_index, deadline, submitted, completed, input_bytes,
                           result.output_bytes, result.result_tag, result.result_pts, result.flags,
                           result.status, result.error_code, result.cycles))
            if ((result.status & 7) != 2 or result.error_code or not payload
                    or len(payload) != result.output_bytes or result.result_tag != tag or result.result_pts != pts):
                raise ValueError(f'invalid completion at tag {tag}, status={result.status:#x}, error={result.error_code}')
            stream.write(payload)
        cpu_ns = time.process_time_ns() - cpu_start
    latency_boundary = ('before submit ioctl through user-observed DMA-fenced reap'
                        if codec.queue_depth > 1 else 'before submit ioctl through DMA fence and ioctl return')
    metadata = {'signature': f'{codec.signature:#x}', 'queue_depth': codec.queue_depth, 'frames': frames,
                'source_frames': len(units), 'first_pts': first_pts, 'paced': paced,
                'pace_fps': pace_fps if paced else None,
                'input_sha256': manifest['input_sha256'], 'time_base': manifest['time_base'],
                'host_process_cpu_ns': cpu_ns, 'job_timer': 'PCIe application clock cycles',
                'latency_boundary': latency_boundary,
                'capture_mode': 'compressed input and output only',
                'input_codec': input_codec, 'input_format': f'{codec.input_format:#x}',
                'input_capacity': codec.input_capacity, 'output_capacity': codec.capacity}
    (out / 'run.json').write_text(json.dumps(metadata, indent=2) + '\n')
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('device', type=Path)
    parser.add_argument('input', type=Path)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--frames', type=int, help='total frames, repeating the closed playlist as needed')
    parser.add_argument('--first-pts', type=int, default=0)
    pacing = parser.add_mutually_exclusive_group()
    pacing.add_argument('--unpaced', action='store_true')
    pacing.add_argument('--pace-fps', type=int, default=30,
                        help='host submission cadence for benchmark replay (default 30)')
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    descriptor = os.open(args.device, os.O_RDWR | os.O_CLOEXEC)
    try:
        with args.input.open('rb') as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
            metadata = capture(Codec(descriptor), manifest, data, args.out, args.frames,
                               args.first_pts, not args.unpaced, args.pace_fps)
    finally:
        os.close(descriptor)
    print(json.dumps(metadata))


if __name__ == '__main__':
    main()
