"""Submit a compressed HEVC or ProRes playlist and capture codec completions."""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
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


def load_pair_packer(path):
    pack = ct.CDLL(str(path.resolve())).scu200_pack_prores_pair
    pack.argtypes = (ct.c_void_p, ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.c_uint32, ct.c_uint32)
    pack.restype = ct.c_size_t
    return pack


def striped_pair_size(pictures):
    return 32 + sum((length + 31) & ~31 for length in pictures)


class Codec:
    def __init__(self, descriptor, pair_packer=None):
        self.fd = descriptor
        self.pair_packer = pair_packer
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

    def load_packet(self, packet, pictures=None):
        if pictures is not None:
            size = self.pair_packer(self.input, self.input_capacity, packet, len(packet), *pictures)
            if size == 0 or size != striped_pair_size(pictures):
                raise ValueError('could not pack the two ProRes pictures')
            return size
        if not 0 < len(packet) <= self.input_capacity:
            raise ValueError('compressed picture exceeds the SCU200 input capacity')
        ct.memmove(self.input, packet, len(packet))
        return len(packet)

    def transfer(self, operation, data):
        buffer = bytearray(data)
        fcntl.ioctl(self.fd, operation, buffer, True)
        return type(data).from_buffer_copy(buffer)

    def reset(self):
        fcntl.ioctl(self.fd, ioctl_number(0, 0x51))

    def payload(self, job):
        valid = (job.status & 7) == 2 and not job.error_code and 0 < job.output_bytes <= self.capacity
        return ct.string_at(self.output, job.output_bytes) if valid else b''

    def submit(self, packet, tag, pts, pictures=None):
        input_bytes = self.load_packet(packet, pictures)
        job = Job(input=ct.addressof(self.input), output=ct.addressof(self.output), pts=pts,
                  input_bytes=input_bytes, output_capacity=self.capacity, tag=tag)
        start = time.monotonic_ns()
        result = self.transfer(ioctl_number(3, 0x52, Job), job)
        return start, time.monotonic_ns(), result, self.payload(result)

    def enqueue(self, packet, tag, pts, pictures=None):
        input_bytes = self.load_packet(packet, pictures)
        job = Job(input=ct.addressof(self.input), pts=pts, input_bytes=input_bytes,
                  output_capacity=self.capacity, tag=tag)
        start = time.monotonic_ns()
        try:
            self.transfer(ioctl_number(1, 0x53, Job), job)
        except BlockingIOError:
            return None
        return start, time.monotonic_ns()

    def reap(self):
        job = Job(output=ct.addressof(self.output), output_capacity=self.capacity)
        start = time.monotonic_ns()
        try:
            result = self.transfer(ioctl_number(3, 0x54, Job), job)
        except BlockingIOError:
            return None
        return start, time.monotonic_ns(), result, self.payload(result)


def validate_input(manifest, data, capacity):
    input_codec = manifest.get('input_codec', 'hevc')
    if input_codec not in ('hevc', 'prores'):
        raise ValueError(f'unsupported compressed input codec {input_codec!r}')
    if manifest['time_base'] != [1, 30] or hashlib.sha256(data).hexdigest() != manifest['input_sha256']:
        raise ValueError('compressed input hash or time base differs from the manifest')
    units = manifest['access_units']
    if not units:
        raise ValueError('the playlist must contain at least one picture')
    pictures_per_job = manifest.get('pictures_per_job', 1)
    if pictures_per_job != 1 and (pictures_per_job != 2 or input_codec != 'prores'):
        raise ValueError('only ProRes picture pairs are supported')
    stripe_bytes = manifest.get('stripe_bytes', 0)
    if stripe_bytes and (stripe_bytes != 32 or pictures_per_job != 2):
        raise ValueError('ProRes pairs must use 32-byte stripes')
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
            lengths = unit.get('picture_sizes', [size])
            if len(lengths) != pictures_per_job:
                raise ValueError(f'invalid ProRes picture count at PTS {unit["pts"]}')
            if stripe_bytes:
                header = data[offset:offset + 32]
                if (len(header) != 32 or header[:4] != b'pair' or
                        header[12] not in (0, 1) or any(header[13:]) or
                        [int.from_bytes(header[i:i + 4], 'little') for i in (4, 8)] != lengths or
                        size != 32 + sum((length + 31) & ~31 for length in lengths)):
                    raise ValueError(f'invalid ProRes stripe header at PTS {unit["pts"]}')
                for index, length in enumerate(lengths):
                    position = offset + 32 * (index + 1)
                    icpf = data[position:position + 8]
                    if length < 8 or icpf[4:] != b'icpf' or int.from_bytes(icpf[:4], 'big') != length:
                        raise ValueError(f'invalid striped ProRes picture at PTS {unit["pts"]}')
                offset += size
                continue
            position = offset
            for index, length in enumerate(lengths):
                icpf = data[position:position + 8]
                if (length < 8 or position + length > offset + size or
                        icpf[4:] != b'icpf' or int.from_bytes(icpf[:4], 'big') != length):
                    raise ValueError(f'invalid ProRes picture header at PTS {unit["pts"]}')
                position += length
                if index + 1 < len(lengths):
                    pad = -length % 32
                    if position + pad > offset + size or any(data[position:position + pad]):
                        raise ValueError(f'invalid ProRes alignment bytes at PTS {unit["pts"]}')
                    position += pad
            if position != offset + size:
                raise ValueError(f'ProRes picture sizes do not match the job at PTS {unit["pts"]}')
        offset += size
    if offset != len(data):
        raise ValueError('access units do not cover the supplied input')
    return units


def frame_source(units, data, tag, live_pairs):
    source_index = tag % len(units)
    unit = units[source_index]
    packet = data[unit['offset']:unit['offset'] + unit['size']]
    pictures = unit['picture_sizes'] if live_pairs else None
    size = striped_pair_size(pictures) if live_pairs else len(packet)
    return source_index, packet, pictures, size


def serial_results(codec, units, data, frames, first_pts, start, pace_fps):
    for tag in range(frames):
        deadline = start + tag * 1_000_000_000 // pace_fps if pace_fps else 0
        remaining = deadline - time.monotonic_ns()
        if remaining > 0:
            time.sleep(remaining / 1_000_000_000)
        source_index, packet, pictures, size = frame_source(units, data, tag, codec.pair_packer is not None)
        submitted, completed, result, payload = codec.submit(packet, tag, first_pts + tag, pictures)
        yield tag, source_index, deadline, size, submitted, 0, 0, completed, result, payload


def queued_results(codec, units, data, frames, first_pts, start, pace_fps, jobs_per_release=1):
    pending = deque()
    next_tag = 0
    poll_ns = 200_000
    last_progress = start
    while next_tag < frames or pending:
        if next_tag < frames and len(pending) < codec.queue_depth:
            deadline = start + (next_tag // jobs_per_release) * 1_000_000_000 // pace_fps if pace_fps else 0
            if deadline <= time.monotonic_ns():
                source_index, packet, pictures, size = frame_source(
                    units, data, next_tag, codec.pair_packer is not None)
                submitted = codec.enqueue(packet, next_tag, first_pts + next_tag, pictures)
                if submitted is not None:
                    pending.append((next_tag, source_index, deadline, size, *submitted))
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


def write_capture_record(stream, rows, record, payload, observations, predecessor=None):
    if predecessor is not None:
        predecessor.result()
    if observations is None:
        rows.writerow(record)
    else:
        started = time.monotonic_ns()
    if payload:
        stream.write(payload)
    if observations is not None:
        rows.writerow(record + observations + (started, time.monotonic_ns()))


def capture(codec, manifest, data, out, frames, first_pts, paced, pace_fps=30, observe_host=False,
            writer_queue=0):
    input_codec = manifest.get('input_codec', 'hevc')
    output_codec = manifest.get('output_codec', 'av1')
    output_names = {'av1': 'capture.obu', 'h264': 'capture.h264', 'hevc': 'capture.hevc'}
    if not isinstance(output_codec, str) or output_codec not in output_names:
        raise ValueError(f'unsupported output codec {output_codec!r}')
    output_name = output_names[output_codec]
    expected_format = {'hevc': 0x00000000, 'prores': 0x66706369}.get(input_codec)
    if codec.input_format != expected_format:
        raise ValueError(f'SCU200 image input format {codec.input_format:#x} differs from requested {input_codec}')
    units = validate_input(manifest, data, codec.input_capacity)
    if codec.pair_packer is not None:
        if manifest.get('pictures_per_job') != 2 or manifest.get('stripe_bytes'):
            raise ValueError('live striping requires a sequential ProRes pair playlist')
        if any(striped_pair_size(unit['picture_sizes']) > codec.input_capacity for unit in units):
            raise ValueError('a striped ProRes pair would exceed the SCU200 input capacity')
    frames = len(units) if frames is None else frames
    if not 0 < frames <= 2**32 or not 0 <= first_pts <= 2**64 - frames:
        raise ValueError('capture does not fit the hardware tag and PTS fields')
    if paced and not 1 <= pace_fps <= 1_000_000_000:
        raise ValueError('pace-fps must give deadlines at least one nanosecond apart')
    if observe_host and codec.queue_depth <= 1:
        raise ValueError('host timing observations require the asynchronous queue')
    if writer_queue < 0:
        raise ValueError('writer queue size must be nonnegative')
    out.mkdir(parents=True, exist_ok=False)
    codec.reset()
    sink_pool = ThreadPoolExecutor(max_workers=1) if writer_queue else nullcontext()
    with ((out / output_name).open('wb') as stream,
          (out / 'packets.csv').open('w', newline='') as log, sink_pool as writer):
        rows = csv.writer(log)
        writes = deque()
        header = ('tag', 'pts', 'source_index', 'deadline_ns', 'submit_ns', 'complete_ns',
                  'input_bytes', 'output_bytes', 'result_tag', 'result_pts', 'flags',
                  'status', 'error_code', 'job_cycles')
        if observe_host:
            header += ('submit_done_ns', 'reap_begin_ns', 'sink_begin_ns', 'sink_done_ns')
        rows.writerow(header)
        cpu_start = time.process_time_ns()
        start = time.monotonic_ns()
        results = queued_results if codec.queue_depth > 1 else serial_results
        for (tag, source_index, deadline, input_bytes, submitted, submit_done, reap_started,
             completed, result, payload) in results(
                 codec, units, data, frames, first_pts, start, pace_fps if paced else None):
            pts = first_pts + tag
            record = (tag, pts, source_index, deadline, submitted, completed, input_bytes,
                      result.output_bytes, result.result_tag, result.result_pts, result.flags,
                      result.status, result.error_code, result.cycles)
            valid = ((result.status & 7) == 2 and not result.error_code and payload
                     and len(payload) == result.output_bytes and result.result_tag == tag and result.result_pts == pts)
            observations = (submit_done, reap_started) if observe_host else None
            if not valid:
                for write in writes:
                    write.result()
                write_capture_record(stream, rows, record, b'', observations)
                raise ValueError(f'invalid completion at tag {tag}, status={result.status:#x}, error={result.error_code}')
            if writer is None:
                write_capture_record(stream, rows, record, payload, observations)
            else:
                while writes and (writes[0].done() or len(writes) >= writer_queue):
                    writes.popleft().result()
                predecessor = writes[-1] if writes else None
                writes.append(writer.submit(write_capture_record, stream, rows, record, payload,
                                            observations, predecessor))
        for write in writes:
            write.result()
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
    if codec.pair_packer is not None:
        metadata['live_prores_pair_packing'] = True
    if 'output_codec' in manifest:
        metadata.update(output_codec=output_codec, output_file=output_name)
    if writer_queue:
        metadata['writer_queue'] = writer_queue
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
    parser.add_argument('--pack-prores-pairs', type=Path,
                        help='use this compiled library to stripe ProRes pairs at submission time')
    parser.add_argument('--observe-host', action='store_true',
                        help='record queue ioctl and output-write timestamps in packets.csv')
    parser.add_argument('--writer-queue', type=int, default=0,
                        help='buffer this many completions for a background output writer')
    pacing = parser.add_mutually_exclusive_group()
    pacing.add_argument('--unpaced', action='store_true')
    pacing.add_argument('--pace-fps', type=int, default=30,
                        help='host submission cadence for benchmark replay (default 30)')
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    pair_packer = load_pair_packer(args.pack_prores_pairs) if args.pack_prores_pairs else None
    descriptor = os.open(args.device, os.O_RDWR | os.O_CLOEXEC)
    try:
        with args.input.open('rb') as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
            metadata = capture(Codec(descriptor, pair_packer), manifest, data, args.out, args.frames,
                               args.first_pts, not args.unpaced, args.pace_fps, args.observe_host,
                               args.writer_queue)
    finally:
        os.close(descriptor)
    print(json.dumps(metadata))


if __name__ == '__main__':
    main()
