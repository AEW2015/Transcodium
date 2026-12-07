"""Replay real media payloads through the Verilator framer and stock receivers."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
import functools
import hashlib
import http.server
import json
from pathlib import Path
import re
import shutil
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import URLError
from urllib.request import urlopen

from benchmark import model_version
from rtmp_fixture import publish
from test import HERE, build_model, verilator_command


sys.path.insert(0, str(HERE.parent / "benchmarks" / "streaming"))
from codec_controls import check, ffmpeg


FRAMES = 24
FPS = 30
HOST = "127.0.0.1"
DESCRIPTOR = struct.Struct("<BBBBHHHHIIII")


@dataclass
class Packet:
    data: bytes
    mode: int
    marker: bool = False
    frame_id: bool = False
    payload_type: int = 96
    size: int | None = None
    sequence: int = 0
    row: int = 0
    offset: int = 0
    timestamp: int = 0
    stream_id: int = 0
    extra: int = 0

    def serialize(self):
        length = len(self.data)
        return DESCRIPTOR.pack(self.mode, self.marker | (self.frame_id << 1),
                               self.payload_type, 0, self.size if self.size is not None else length,
                               self.sequence, self.row, self.offset, self.timestamp, self.stream_id,
                               self.extra, length) + self.data


class Replay:
    def __init__(self, args, directory):
        self.path = directory
        directory.mkdir()
        self.executable = build_model(args, "stream_framer", [
            HERE / "stream_framer.sv", HERE / "stream_framer_replay.cpp"], directory)
        self.replays = 0
        self.packets = 0
        self.cycles = 0

    def frame(self, packets):
        self.replays += 1
        source = self.path / f"input-{self.replays}.bin"
        output = self.path / f"output-{self.replays}.bin"
        with source.open("wb") as stream:
            for packet in packets:
                stream.write(packet.serialize())
        count, cycles = map(int, check([str(self.executable), str(source), str(output)]).split())
        self.packets += count
        self.cycles += cycles
        buffer = output.read_bytes()
        offset = 0
        framed = []
        while offset < len(buffer):
            size, = struct.unpack_from("<I", buffer, offset)
            offset += 4
            packet = buffer[offset:offset + size]
            if not size or len(packet) != size:
                raise ValueError("truncated RTL replay entry")
            framed.append(packet)
            offset += size
        if len(framed) != count:
            raise ValueError("miscounted RTL output packets")
        return framed


def make_source(args, directory, hue=0):
    path = directory / "test.mp4"
    check(ffmpeg(args.ffmpeg) + [
        "-f", "lavfi", "-i", f"testsrc2=size=352x288:rate={FPS}",
        "-frames:v", str(FRAMES), "-threads:v", "1", "-vf", f"hue=h={hue}", "-pix_fmt", "yuv420p",
        "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
        "-g", "12", "-keyint_min", "12", "-sc_threshold", "0", "-bf", "0",
        "-x264-params", "aud=1:repeat-headers=1", str(path)])
    return path


def decoded_hashes(args, input_options, count=FRAMES, pixel_format="yuv420p", stream=0):
    return frame_digests(check(ffmpeg(args.ffmpeg) + input_options + [
        "-map", f"0:v:{stream}", "-an", "-threads:v", "1", "-c:v", "rawvideo",
        "-pix_fmt", pixel_format, "-fps_mode", "passthrough", "-f", "framehash", "-"]), count)


def frame_digests(text, count):
    hashes = [line.rsplit(",", 1)[-1].strip() for line in text.splitlines()
              if line and not line.startswith("#")]
    if len(hashes) != count:
        raise ValueError(f"decoded {len(hashes)} frames, expected {count}")
    return hashes


def preserved(expected, actual):
    if expected != actual:
        raise ValueError("receiver reconstruction differs from the baseline")
    return {"decoded_frames": len(expected), "exact": True,
            "ordered_decoded_frame_hashes_sha256": hashlib.sha256("".join(actual).encode()).hexdigest()}


def ts_payloads(data, mode):
    if len(data) % 188:
        raise ValueError("incomplete transport packet")
    for offset in range(0, len(data), 188):
        packet = data[offset:offset + 188]
        if packet[0] != 0x47 or packet[1] & 0x80 or packet[3] & 0xc0:
            raise ValueError("invalid or scrambled TS input packet")
        start = 4 + (packet[4] + 1 if packet[3] & 0x20 else 0)
        if packet[3] & 0x10 and start < 188:
            yield Packet(packet[start:], mode, marker=bool(packet[1] & 0x40),
                         stream_id=((packet[1] & 0x1f) << 8) | packet[2],
                         sequence=packet[3] & 0x0f)


class QuietHTTP(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


@contextmanager
def http_origin(directory):
    handler = functools.partial(QuietHTTP, directory=str(directory))
    with http.server.ThreadingHTTPServer((HOST, 0), handler) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            yield f"http://{HOST}:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


def mpegts(args, replay, directory, source):
    capture = directory / "oracle.ts"
    candidate = directory / "rtl.ts"
    check(ffmpeg(args.ffmpeg) + ["-i", str(source), "-an", "-c:v", "copy",
                                "-mpegts_flags", "+pat_pmt_at_frames", "-f", "mpegts", str(capture)])
    candidate.write_bytes(b"".join(replay.frame(ts_payloads(capture.read_bytes(), 9))))
    return preserved(decoded_hashes(args, ["-i", str(capture)]),
                     decoded_hashes(args, ["-i", str(candidate)]))


def srt_payload(args, replay, directory, source):
    baseline = directory / "source.ts"
    check(ffmpeg(args.ffmpeg) + ["-i", str(source), "-an", "-c:v", "copy",
                                "-f", "mpegts", str(baseline)])
    wire = b"".join(replay.frame(ts_payloads(baseline.read_bytes(), 7)))
    return baseline, wire


def srt_transfer(args, wire, received, listener_port, caller_port, drain_seconds=0.4):
    target = f"srt://{HOST}:{listener_port}"
    relay = f"srt://{HOST}:{caller_port}"
    data = ["-f", "data", "-raw_packet_size", "1316"]
    mapping = ["-map", "0:0", "-c", "copy"]
    listener = ffmpeg(args.ffmpeg) + [
        *data, "-i", target + "?mode=listener&transtype=file&listen_timeout=4000000&timeout=4000000&nakreport=1",
        *mapping, "-fs", str(len(wire)), "-f", "data", str(received)]
    caller = ffmpeg(args.ffmpeg) + [
        *data, "-i", "pipe:0", *mapping, "-flush_packets", "1", "-f", "data",
        relay + "?mode=caller&transtype=file&pkt_size=1316&linger=2"]
    start = time.perf_counter()
    with subprocess.Popen(listener, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as sink:
        try:
            time.sleep(0.35)
            with subprocess.Popen(caller, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.PIPE) as source_process:
                try:
                    for offset in range(0, len(wire), 1316):
                        source_process.stdin.write(wire[offset:offset + 1316])
                        source_process.stdin.flush()
                        time.sleep(0.002)
                    drain_deadline = time.perf_counter() + drain_seconds
                    while sink.poll() is None and time.perf_counter() < drain_deadline:
                        time.sleep(0.025)
                    source_process.stdin.close()
                    source_process.wait(timeout=6)
                finally:
                    if source_process.poll() is None:
                        source_process.kill()
                        source_process.wait()
            _, errors = sink.communicate(timeout=8)
        finally:
            if sink.poll() is None:
                sink.kill()
                sink.wait()
    if not received.is_file() or received.read_bytes() != wire:
        seen = received.stat().st_size if received.is_file() else 0
        raise ValueError(f"SRT received {seen}/{len(wire)} bytes: {errors.decode(errors='replace').strip()}")
    return time.perf_counter() - start


def srt(args, replay, directory, source):
    baseline, wire = srt_payload(args, replay, directory, source)
    received = directory / "received.ts"
    port = free_udp_port()
    srt_transfer(args, wire, received, port, port)
    return {"exact_srt_bytes": len(wire),
            **preserved(decoded_hashes(args, ["-i", str(baseline)]),
                        decoded_hashes(args, ["-i", str(received)]))}


def hls(args, replay, directory, source):
    original, candidate = directory / "original", directory / "framed"
    original.mkdir()
    check(ffmpeg(args.ffmpeg) + ["-i", str(source), "-an", "-c:v", "copy", "-f", "hls",
                                "-hls_time", "0.4", "-hls_playlist_type", "vod",
                                "-hls_segment_filename", "part-%02d.ts", "media.m3u8"], cwd=original)
    shutil.copytree(original, candidate)
    segments = sorted(candidate.glob("part-*.ts"))
    if len(segments) != 2:
        raise ValueError(f"unexpected HLS segment count {len(segments)}")
    for path in segments:
        path.write_bytes(b"".join(replay.frame(ts_payloads(path.read_bytes(), 11))))
    with http_origin(directory) as origin:
        evidence = preserved(decoded_hashes(args, ["-i", f"{origin}/original/media.m3u8"]),
                             decoded_hashes(args, ["-i", f"{origin}/framed/media.m3u8"]))
    return {"http_segments": len(segments), **evidence}


def mp4_boxes(data):
    offset = 0
    while offset < len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        if length < 8 or offset + length > len(data):
            raise ValueError("invalid or extended ISO BMFF box size in the fixture")
        box = data[offset:offset + length]
        yield kind, box
        offset += length


def dash(args, replay, directory, source):
    original, candidate = directory / "original", directory / "framed"
    original.mkdir()
    check(ffmpeg(args.ffmpeg) + ["-i", str(source), "-map", "0:v:0", "-map", "0:v:0",
                                "-an", "-c:v:0", "copy", "-c:v:1", "libx264", "-threads:v:1", "1",
                                "-preset:v:1", "ultrafast", "-tune:v:1", "zerolatency",
                                "-filter:v:1", "scale=176:144", "-g:v:1", "12",
                                "-sc_threshold:v:1", "0", "-bf:v:1", "0", "-crf:v:1", "31",
                                "-f", "dash", "-seg_duration", "0.4", "-adaptation_sets",
                                "id=0,streams=v", "stream.mpd"], cwd=original)
    shutil.copytree(original, candidate)
    segments = sorted(candidate.glob("chunk-stream*.m4s"))
    if len(segments) != 4:
        raise ValueError(f"expected two fragments per representation, got {len(segments)}")
    count = 0
    for path in segments:
        initial = path.read_bytes()
        boxes = list(mp4_boxes(initial))
        payloads = [Packet(box[8:], 12) for kind, box in boxes if kind == b"mdat"]
        replacements = iter(replay.frame(payloads))
        result = b"".join(next(replacements) if kind == b"mdat" else box for kind, box in boxes)
        if initial != result:
            raise ValueError("RTL changed ISO BMFF media fragment bytes")
        path.write_bytes(result)
        count += len(payloads)
    with http_origin(directory) as origin:
        reps = [preserved(decoded_hashes(args, ["-i", f"{origin}/original/stream.mpd"], stream=rep),
                          decoded_hashes(args, ["-i", f"{origin}/framed/stream.mpd"], stream=rep))
                for rep in (0, 1)]
    return {"http_segments": len(segments), "bit_exact_mdat_boxes": count, "representations": reps}


def uvc(args, replay, directory, source):
    check(ffmpeg(args.ffmpeg) + ["-i", str(source), "-an", "-threads:v", "1",
                                "-c:v", "mjpeg", "-q:v", "6", "-f", "image2",
                                str(directory / "frame-%03d.jpg")])
    images = [path.read_bytes() for path in sorted(directory.glob("frame-*.jpg"))]
    fragments = (Packet(image[pos:pos + 1022], 3, marker=pos + 1022 >= len(image),
                        frame_id=bool(index % 2))
                 for index, image in enumerate(images) for pos in range(0, len(image), 1022))
    reconstructed, current = [], bytearray()
    for packet in replay.frame(fragments):
        length, flags = packet[:2]
        if length != 2 or flags & 1 != len(reconstructed) % 2:
            raise ValueError("bad UVC header or frame ID")
        current.extend(packet[length:])
        if flags & 2:
            reconstructed.append(bytes(current))
            current.clear()
    if current or images != reconstructed:
        raise ValueError("UVC reassembled image bytes changed")
    raw, received = directory / "oracle.mjpg", directory / "uvc.mjpg"
    raw.write_bytes(b"".join(images))
    received.write_bytes(b"".join(reconstructed))
    return {"bit_exact_jpegs": len(images),
            **preserved(decoded_hashes(args, ["-i", str(raw)]), decoded_hashes(args, ["-i", str(received)]))}


def raw_video_capture(args, source, directory, pix_fmt, size, frames):
    path = directory / f"source-{pix_fmt}.raw"
    check(ffmpeg(args.ffmpeg) + ["-i", str(source), "-frames:v", str(frames),
                                "-vf", f"scale={size[0]}:{size[1]}", "-c:v", "rawvideo",
                                "-threads:v", "1", "-pix_fmt", pix_fmt, "-f", "rawvideo", str(path)])
    return path.read_bytes()


def ndi(args, replay, directory, source):
    width, height, frames = 1280, 720, 2
    active_row, padding = 2 * width, 32
    exact = raw_video_capture(args, source, directory, "uyvy422", (width, height), frames)
    frame_bytes = active_row * height
    if len(exact) != frame_bytes * frames:
        raise ValueError("NDI source raster size mismatch")
    requests = []
    for frame in range(frames):
        base = frame * frame_bytes
        padded = b"".join(exact[pos:pos + active_row] + bytes([0xab]) * padding
                          for pos in range(base, base + frame_bytes, active_row))
        requests.append(Packet(padded, 6, size=height, row=active_row, offset=active_row + padding))
    observed = b"".join(replay.frame(requests))
    if observed != exact:
        raise ValueError("NDI stride stripping changed visible UYVY bytes")
    return {"frames": frames, "size": [width, height], "pixel_format": "uyvy422",
            "visible_bytes": len(observed), "exact": True, "sha256": hashlib.sha256(observed).hexdigest()}


def gvsp(args, replay, directory, source):
    width, height, frames = 352, 288, 3
    exact = raw_video_capture(args, source, directory, "gray", (width, height), frames)
    frame_bytes = width * height
    if len(exact) != frame_bytes * frames:
        raise ValueError("GVSP source raster size mismatch")
    requests = []
    for frame in range(frames):
        base = frame * frame_bytes
        for index, pos in enumerate(range(base, base + frame_bytes, 1464), start=1):
            requests.append(Packet(exact[pos:min(pos + 1464, base + frame_bytes)], 2,
                                   sequence=frame + 1, extra=index))
    observed = bytearray()
    previous_block, next_packet = 0, 1
    for packet in replay.frame(requests):
        status, block, packet_type = struct.unpack_from(">HHB", packet)
        packet_id = int.from_bytes(packet[5:8], "big")
        if previous_block != block:
            if block != previous_block + 1 or len(observed) != previous_block * frame_bytes:
                raise ValueError("invalid GVSP block order")
            previous_block, next_packet = block, 1
        if status or packet_type != 3 or packet_id != next_packet:
            raise ValueError("invalid GVSP data packet")
        next_packet += 1
        observed.extend(packet[8:])
    if observed != exact:
        raise ValueError("GVSP data packets did not reconstruct the source images")
    return {"frames": frames, "size": [width, height], "pixel_format": "gray",
            "exact": True, "sha256": hashlib.sha256(observed).hexdigest()}


def h264_access_units(args, directory, source):
    path = directory / "fixture.h264"
    check(ffmpeg(args.ffmpeg) + ["-i", str(source), "-an", "-c:v", "copy",
                                "-bsf:v", "h264_mp4toannexb", "-f", "h264", str(path)])
    elements = re.split(b"\x00\x00\x00?\x01", path.read_bytes())
    units, current, parameters = [], [], {}
    for nal in (nal for nal in elements if nal):
        kind = nal[0] & 31
        if kind == 9 and any(1 <= (prior[0] & 31) <= 5 for prior in current):
            units.append(current)
            current = []
        if kind in (7, 8):
            parameters.setdefault(kind, nal)
        current.append(nal)
    if current:
        units.append(current)
    if len(units) != FRAMES or set(parameters) != {7, 8}:
        raise ValueError("expected H.264 parameter sets and an AUD for every picture")
    return units, parameters


def rtp_h264_payloads(unit, max_payload=1100):
    for nal in unit:
        if len(nal) <= max_payload:
            yield nal
            continue
        size = max_payload - 2
        for pos in range(1, len(nal), size):
            header = (nal[0] & 31) | (128 if pos == 1 else 0) | (64 if pos + size >= len(nal) else 0)
            yield bytes([(nal[0] & 0xe0) | 28, header]) + nal[pos:pos + size]


def prepare_h264_rtp(args, replay, directory, source, mode, repeats=1):
    access_units, parameters = h264_access_units(args, directory, source)
    requests, counts = [], []
    for frame, unit in enumerate(access_units * repeats + access_units[:3]):
        fragments = list(rtp_h264_payloads(unit))
        counts.append(len(fragments))
        for index, fragment in enumerate(fragments):
            requests.append(Packet(fragment, mode, marker=index + 1 == len(fragments),
                                   sequence=1000 + len(requests), timestamp=3000 * frame,
                                   stream_id=0x4ad31000))
    packets = replay.frame(requests)
    groups, offset = [], 0
    for count in counts:
        groups.append(packets[offset:offset + count])
        offset += count
    fmtp = "packetization-mode=1;sprop-parameter-sets=" + ",".join(
        base64.b64encode(parameters[kind]).decode("ascii") for kind in (7, 8))
    return groups, fmtp


def sdp(port, codec, fmtp, control=False):
    return (f"v=0\r\no=- 1 1 IN IP4 {HOST}\r\ns=Transcodium loopback\r\n"
            f"c=IN IP4 {HOST}\r\nt=0 0\r\nm=video {port} RTP/AVP 96\r\n"
            f"a=rtpmap:96 {codec}/90000\r\na=fmtp:96 {fmtp}\r\n" +
            ("a=control:trackID=0\r\n" if control else ""))


def receive_ffmpeg(args, inputs, count=FRAMES, pixel_format="yuv420p", allow_tail_io=False):
    command = ffmpeg(args.ffmpeg) + inputs + [
        "-map", "0:v:0", "-an", "-frames:v", str(count), "-threads:v", "1",
        "-c:v", "rawvideo", "-pix_fmt", pixel_format, "-fps_mode", "passthrough",
        "-flush_packets", "1", "-f", "framehash", "-"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=12)
    except subprocess.TimeoutExpired as error:
        output = error.stdout.decode("utf-8", errors="replace") if isinstance(error.stdout, bytes) else error.stdout
        stderr = error.stderr.decode("utf-8", errors="replace") if isinstance(error.stderr, bytes) else error.stderr
        frames = sum(bool(line) and not line.startswith("#") for line in (output or "").splitlines())
        messages = (stderr or "").strip()
        raise ValueError(f"network receiver timed out after decoding {frames}/{count} frames: {messages}") from error
    if result.returncode:
        frames = sum(bool(line) and not line.startswith("#") for line in result.stdout.splitlines())
        lines = result.stderr.strip().splitlines()
        tail_io = lines and all("demuxing" in line or "Task finished" in line or "Terminating thread" in line
                                for line in lines) and any("Error number -138" in line or "I/O error" in line
                                                           for line in lines)
        if not (allow_tail_io and tail_io and frames == count):
            raise ValueError(f"network receiver decoded {frames}/{count} frames: {result.stderr.strip()}")
    return frame_digests(result.stdout, count)


def free_udp_port():
    for _ in range(32):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind((HOST, 0))
            port = probe.getsockname()[1]
            if port % 2 == 0:
                return port
    raise RuntimeError("could not reserve an even UDP port")


def paced_send(groups, send, stopped=None):
    first = time.perf_counter()
    for index, group in enumerate(groups):
        delay = first + index / FPS - time.perf_counter()
        if stopped is not None:
            if stopped.wait(max(0, delay)):
                return
        elif delay > 0:
            time.sleep(delay)
        for packet in group:
            send(packet)


def udp_receive(args, directory, groups, codec, fmtp, count, pix_fmt):
    port = free_udp_port()
    description = directory / "media.sdp"
    description.write_bytes(sdp(port, codec, fmtp).encode("ascii"))
    inputs = ["-protocol_whitelist", "file,udp,rtp", "-analyzeduration", "250000",
              "-probesize", "32768", "-i", str(description)]
    with ThreadPoolExecutor(max_workers=1) as pool:
        sink = pool.submit(receive_ffmpeg, args, inputs, count, pix_fmt, codec == "raw")
        # Allow the independent receiver to join its UDP socket before the first AU.
        time.sleep(0.35)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            paced_send(groups, lambda packet: sock.sendto(packet, (HOST, port)))
        return sink.result()


def rtp(args, replay, directory, source):
    packets, fmtp = prepare_h264_rtp(args, replay, directory, source, 0, repeats=2)
    actual = udp_receive(args, directory, packets, "H264", fmtp, FRAMES, "yuv420p")
    return {"offered_fps": FPS, "payload": "H.264 including FU-A fragments",
            **preserved(decoded_hashes(args, ["-i", str(source)]), actual)}


class LoopbackRTSP(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        origin = f"rtsp://{HOST}:{self.server.server_address[1]}/example/"
        while True:
            try:
                request = self.rfile.readline()
            except TimeoutError:
                return
            if not request:
                return
            verb, _, version = request.decode("ascii").strip().split()
            if version != "RTSP/1.0":
                raise ValueError("unexpected RTSP version")
            headers = {}
            while line := self.rfile.readline().strip():
                key, value = line.decode("ascii").split(":", 1)
                headers[key.lower()] = value.strip()
            code, body = "200 OK", b""
            response = [f"CSeq: {headers['cseq']}"]
            if verb == "OPTIONS":
                response.append("Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN")
            elif verb == "DESCRIBE":
                body = sdp(0, "H264", self.server.fmtp, control=True).encode("ascii")
                response.extend(["Content-Type: application/sdp", f"Content-Base: {origin}"])
            elif verb == "SETUP":
                if "RTP/AVP/TCP" not in headers.get("transport", ""):
                    code = "461 Unsupported Transport"
                response.extend(["Session: 32d7c001", "Transport: RTP/AVP/TCP;unicast;interleaved=0-1"])
            elif verb == "PLAY":
                response.extend(["Session: 32d7c001",
                                 f"RTP-Info: url={origin}trackID=0;seq=1000;rtptime=0"])
            elif verb != "TEARDOWN":
                code = "405 Method Not Allowed"
            response.append(f"Content-Length: {len(body)}")
            header = "\r\n".join([f"RTSP/1.0 {code}", *response, "", ""])
            self.wfile.write(header.encode("ascii") + body)
            if verb == "PLAY":
                try:
                    paced_send(self.server.groups, self.wfile.write)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return
            if verb == "TEARDOWN":
                return


def rtsp(args, replay, directory, source):
    groups, fmtp = prepare_h264_rtp(args, replay, directory, source, 1)
    with socketserver.ThreadingTCPServer((HOST, 0), LoopbackRTSP) as server:
        server.groups, server.fmtp = groups, fmtp
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            address = f"rtsp://{HOST}:{server.server_address[1]}/example/"
            actual = receive_ffmpeg(args, ["-rtsp_transport", "tcp", "-i", address])
        finally:
            server.shutdown()
            thread.join()
    return {"offered_fps": FPS, "transport": "RTSP 1.0 with TCP interleaved RTP",
            **preserved(decoded_hashes(args, ["-i", str(source)]), actual)}


def rtmp(args, replay, directory, _source):
    tiny = directory / "small.mp4"
    check(ffmpeg(args.ffmpeg) + [
        "-f", "lavfi", "-i", f"nullsrc=s=32x16:r={FPS},geq=lum='64+4*mod(N,24)':cb=128:cr=128",
        "-frames:v", str(FRAMES), "-threads:v", "1", "-pix_fmt", "yuv420p", "-c:v", "libx264",
        "-preset", "ultrafast", "-tune", "zerolatency", "-g", "12", "-bf", "0",
        "-x264-params", "aud=1:repeat-headers=1", str(tiny)])
    units, parameters = h264_access_units(args, directory, tiny)
    sps, pps = parameters[7], parameters[8]
    configuration = (b"\x01" + sps[1:4] + b"\xff\xe1" + struct.pack(">H", len(sps)) + sps
                     + b"\x01" + struct.pack(">H", len(pps)) + pps)
    messages = [(0, b"\x17\0\0\0\0" + configuration)]
    for index, unit in enumerate(units):
        slices = [nal for nal in unit if 1 <= nal[0] & 31 <= 5]
        key = any(nal[0] & 31 == 5 for nal in slices)
        sample = b"".join(struct.pack(">I", len(nal)) + nal for nal in slices)
        messages.append((1000 * index // FPS, bytes([0x17 if key else 0x27, 1, 0, 0, 0]) + sample))
    if any(len(body) > 128 for _, body in messages):
        raise ValueError("tiny RTMP fixture exceeded the supported one-chunk message size")
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        port = probe.getsockname()[1]
    address = f"rtmp://{HOST}:{port}/live"
    with ThreadPoolExecutor(max_workers=1) as pool:
        sink = pool.submit(receive_ffmpeg, args, ["-listen", "1", "-i", f"{address}/transcodium"],
                           FRAMES, "yuv420p", True)
        time.sleep(0.35)
        with socket.create_connection((HOST, port), timeout=5) as connection:
            stream = publish(connection, address)
            packets = replay.frame(Packet(body, 8, timestamp=stamp, stream_id=stream)
                                   for stamp, body in messages)
            paced_send([[packets[0], packets[1]], *([packet] for packet in packets[2:])], connection.sendall)
        actual = sink.result()
    return {"size": [32, 16], "offered_fps": FPS, "max_message_bytes": max(len(body) for _, body in messages),
            **preserved(decoded_hashes(args, ["-i", str(tiny)]), actual)}


def st2110_raw(args, replay, directory, _source):
    width, height, frames = 128, 32, 12
    requests, expected = [], bytearray()
    for frame in range(frames * 3 + 2):
        pixels, cb, cr = [], [], []
        for row in range(height):
            packed = bytearray()
            for x in range(0, width, 2):
                image = frame % frames
                values = (128 + (5 * x + row + image) % 768, 64 + (x + 9 * row + 13 * image) % 876,
                          128 + (x + 3 * row + 2 * image) % 768, 64 + (x + 9 * row + 13 * image + 31) % 876)
                pack = sum(value << (30 - 10 * i) for i, value in enumerate(values))
                packed.extend(pack.to_bytes(5, "big"))
                cb.append(values[0])
                pixels.extend((values[1], values[3]))
                cr.append(values[2])
            requests.append(Packet(bytes(packed), 4, marker=row + 1 == height, row=row,
                                   sequence=400 + len(requests), timestamp=90000 + 3000 * frame,
                                   stream_id=0x4ad32000))
        if frame < frames:
            for plane in (pixels, cb, cr):
                expected.extend(struct.pack(f"<{len(plane)}H", *plane))
    chunks = replay.frame(requests)
    groups = [chunks[i:i + height] for i in range(0, len(chunks), height)]
    actual = udp_receive(args, directory, groups, "raw",
                         f"sampling=YCbCr-4:2:2;width={width};height={height};depth=10;colorimetry=BT709",
                         frames + 6, "yuv422p10le")
    raw = directory / "expected.yuv"
    raw.write_bytes(expected)
    hashes = decoded_hashes(args, ["-f", "rawvideo", "-pixel_format", "yuv422p10le",
                                   "-video_size", f"{width}x{height}", "-framerate", str(FPS),
                                   "-i", str(raw)], count=frames, pixel_format="yuv422p10le")
    # A live RTP receiver can discard its initial packets during source validation.
    # Require a full sequence of exact consecutive frames following acquisition.
    for offset in range(len(actual) - frames + 1):
        if actual[offset] not in hashes:
            continue
        phase = hashes.index(actual[offset])
        aligned = hashes[phase:] + hashes[:phase]
        if actual[offset:offset + frames] == aligned:
            return {"size": [width, height], "offered_fps": FPS,
                    "payload": "RFC 4175 10-bit 4:2:2", "receiver_frames": len(actual),
                    "acquisition_frames": offset, "fixture_start_phase": phase,
                    **preserved(aligned, actual[offset:offset + frames])}
    matching_indices = [hashes.index(digest) if digest in hashes else None for digest in actual]
    raise ValueError(f"raw RTP receiver could not recover an exact sequence: matches {matching_indices}")


def jxs_pictures(data):
    start = 0
    while start < len(data):
        if data[start:start + 2] != b"\xff\x10":
            raise ValueError("missing JPEG XS SOC marker")
        header = start + 2
        while header + 12 <= len(data) and data[header:header + 1] == b"\xff":
            marker, extent = struct.unpack_from(">HH", data, header)
            if marker == 0xff12:
                length, profile, level = struct.unpack_from(">IHH", data, header + 4)
                if length < header + 12 - start or start + length > len(data):
                    raise ValueError("invalid JPEG XS PIH codestream length")
                end = start + length
                if data[end - 2:end] != b"\xff\x11":
                    raise ValueError("JPEG XS codestream length misses the EOC marker")
                yield data[start:end], profile, level
                start = end
                break
            if extent < 2:
                raise ValueError("invalid JPEG XS marker length")
            header += 2 + extent
        else:
            raise ValueError("missing JPEG XS PIH marker")


def box(kind, content):
    return struct.pack(">I4s", len(content) + 8, kind) + content


def picture_segment(codestream, profile, level, frame):
    # ISO/IEC 21122-3 JPEG XS video support and CICP colour metadata.
    megabits_per_second = (8 * len(codestream) * FPS + 999999) // 1000000
    progressive_rate = (1 << 24) | FPS  # Integer frame rate, progressive.
    sample_characteristics = 0x8070  # Valid, 8 bits, 4:2:2.
    timecode = bytes([0, 0, frame // FPS, frame % FPS + 1])
    info = struct.pack(">IIH", megabits_per_second, progressive_rate, sample_characteristics) + timecode
    profile_level = struct.pack(">HH", profile, level)
    colour = struct.pack(">BBBHHHB", 5, 0, 0, 1, 1, 1, 0)  # BT.709 CICP, limited range.
    return box(b"jpvs", box(b"jpvi", info) + box(b"jxpl", profile_level)) + box(b"colr", colour) + codestream


def st2110_xs(args, replay, directory, source):
    width, height, frames = 352, 288, 6
    reference = directory / "source.yuv"
    reference.write_bytes(raw_video_capture(args, source, directory, "yuv422p", (width, height), frames))
    original, reconstructed = directory / "source.jxs", directory / "unpacketized.jxs"
    check([args.jpeg_xs_encoder, "-i", str(reference), "-b", str(original), "-w", str(width),
           "-h", str(height), "--input-depth", "8", "--colour-format", "yuv422",
           "--bpp", "4", "-n", str(frames), "--lp", "1"])
    pictures = list(jxs_pictures(original.read_bytes()))
    if len(pictures) != frames:
        raise ValueError("wrong number of SVT JPEG XS pictures")
    requests, packet_counts = [], []
    for frame, fields in enumerate(pictures):
        segment = picture_segment(*fields, frame)
        pieces = [segment[offset:offset + 1100] for offset in range(0, len(segment), 1100)]
        packet_counts.append(len(pieces))
        for index, part in enumerate(pieces):
            last = index + 1 == len(pieces)
            # RFC 9134 codestream mode, sequential transmission, progressive.
            extra = (1 << 31) | (int(last) << 29) | ((frame % 32) << 22) | index
            requests.append(Packet(part, 5, marker=last, sequence=len(requests),
                                   timestamp=3000 * frame, stream_id=0x4ad33000, extra=extra))
    packets = replay.frame(requests)
    received = bytearray()
    offset = 0
    for frame, count in enumerate(packet_counts):
        payload = bytearray()
        for index, packet in enumerate(packets[offset:offset + count]):
            version, marker_pt, seq, timestamp, ssrc, header = struct.unpack_from(">BBHIII", packet)
            last = index + 1 == count
            expected_header = (1 << 31) | (int(last) << 29) | ((frame % 32) << 22) | index
            if (version, marker_pt, seq, timestamp, ssrc, header) != (
                    128, (128 if last else 0) | 96, offset + index, 3000 * frame, 0x4ad33000, expected_header):
                raise ValueError("unexpected JPEG XS RTP packet counters or marker")
            payload.extend(packet[16:])
        for tag in (b"jpvs", b"colr"):
            length, kind = struct.unpack_from(">I4s", payload)
            if length < 8 or kind != tag or length >= len(payload):
                raise ValueError("JPEG XS packet stream is missing a picture-segment box")
            del payload[:length]
        received.extend(payload)
        offset += count
    if received != original.read_bytes():
        raise ValueError("reassembled JPEG XS bytes differ from the encoder output")
    reconstructed.write_bytes(received)
    restored = directory / "decoded.yuv"
    check([args.jpeg_xs_decoder, "-i", str(reconstructed), "-o", str(restored),
           "-n", str(frames), "--lp", "1"])
    pixels = restored.read_bytes()
    if len(pixels) != width * height * 2 * frames:
        raise ValueError("SVT JPEG XS decoder returned the wrong frame count")
    return {"size": [width, height], "frames": frames, "exact_codestream": True,
            "picture_segment_boxes": True, "decoded_sha256": hashlib.sha256(pixels).hexdigest()}


def webrtc(args, replay, directory, source):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("WebRTC browser verification requires Playwright in the running Python.") from error
    groups, fmtp = prepare_h264_rtp(args, replay, directory, source, 10, repeats=12)
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        web_port = probe.getsockname()[1]
    rtp_port, ice_port = free_udp_port(), free_udp_port()
    while ice_port == rtp_port:
        ice_port = free_udp_port()
    description = "\n".join("      " + line for line in sdp(rtp_port, "H264", fmtp).splitlines())
    config = directory / "mediamtx.yml"
    config.write_text(f"""logLevel: warn
rtsp: no
rtmp: no
hls: no
srt: no
webrtc: yes
webrtcAddress: {HOST}:{web_port}
webrtcLocalUDPAddress: {HOST}:{ice_port}
webrtcIPsFromInterfaces: no
webrtcAdditionalHosts: [{HOST}]
paths:
  fixture:
    source: udp+rtp://{HOST}:{rtp_port}
    rtpSDP: |
{description}
""", encoding="ascii")
    url = f"http://{HOST}:{web_port}/fixture/"
    stopped = threading.Event()
    log = directory / "relay.log"
    with log.open("wb") as file, subprocess.Popen([args.mediamtx, str(config)], stdout=file,
                                                   stderr=subprocess.STDOUT) as relay:
        try:
            for _ in range(60):
                try:
                    with urlopen(url, timeout=0.25):
                        break
                except (URLError, OSError):
                    if relay.poll() is not None:
                        raise RuntimeError(log.read_text(encoding="utf-8", errors="replace"))
                    time.sleep(0.05)
            else:
                raise RuntimeError("MediaMTX did not open its local WebRTC page")
            with (ThreadPoolExecutor(max_workers=1) as pool,
                  socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender):
                task = pool.submit(paced_send, groups, lambda pkt: sender.sendto(pkt, (HOST, rtp_port)), stopped)
                try:
                    with sync_playwright() as automation:
                        browser = automation.chromium.launch(headless=True, executable_path=args.browser)
                        page = browser.new_page()
                        page.goto(url, wait_until="domcontentloaded", timeout=8000)
                        page.wait_for_function("""() => {
                            const video = document.querySelector('video');
                            return video?.videoWidth === 352 && video.videoHeight === 288
                                && video.getVideoPlaybackQuality().totalVideoFrames >= 15;
                        }""", timeout=8500)
                        evidence = page.locator("video").evaluate("""video => {
                            const stats = video.getVideoPlaybackQuality();
                            return {displayed_size: [video.videoWidth, video.videoHeight],
                                    video_frames: stats.totalVideoFrames,
                                    dropped_frames: stats.droppedVideoFrames};
                        }""")
                        evidence["browser_version"] = browser.version
                        browser.close()
                except Exception as error:
                    # Preserve the external browser error and the bounded relay diagnostics.
                    raise RuntimeError(f"WebRTC browser check: {error}; relay: " +
                                       log.read_text(encoding="utf-8", errors="replace").strip()) from error
                finally:
                    stopped.set()
                task.result()
        finally:
            if relay.poll() is None:
                relay.terminate()
                try:
                    relay.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    relay.kill()
                    relay.wait()
    return {"offered_fps": FPS, "transport": "RTL clear H.264 RTP through MediaMTX WHEP",
            "relay": model_version([args.mediamtx, "--version"]), **evidence}


TESTS = {"mpeg-ts": mpegts, "hls": hls, "dash": dash, "uvc": uvc, "ndi": ndi, "gvsp": gvsp,
         "rtp": rtp, "rtsp": rtsp, "st2110-20": st2110_raw, "srt": srt, "st2110-22": st2110_xs,
         "rtmp": rtmp, "webrtc": webrtc}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--jpeg-xs-encoder")
    parser.add_argument("--jpeg-xs-decoder")
    parser.add_argument("--mediamtx", help="MediaMTX binary for the WebRTC fixture")
    parser.add_argument("--browser", help="path to a Chromium-based browser for Playwright")
    parser.add_argument("--profile", action="append", choices=tuple(TESTS))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    requested = args.profile or list(TESTS)
    if len(requested) != len(set(requested)):
        parser.error("each interop profile must occur once")
    results = {}
    with tempfile.TemporaryDirectory(prefix="transcodium-interop-") as temp:
        directory = Path(temp)
        source = make_source(args, directory)
        replay = Replay(args, directory / "replay")
        for name in requested:
            if name == "st2110-22" and not (args.jpeg_xs_encoder and args.jpeg_xs_decoder):
                results[name] = {"status": "unavailable", "reason": "Supply both SVT-JPEG-XS applications."}
                continue
            if name == "webrtc" and not args.mediamtx:
                results[name] = {"status": "unavailable", "reason": "Supply MediaMTX for the browser fixture."}
                continue
            work = directory / name
            work.mkdir()
            packets_before, cycles_before = replay.packets, replay.cycles
            try:
                evidence = {"status": "verified", **TESTS[name](args, replay, work, source)}
            except (RuntimeError, OSError, EOFError, ValueError, subprocess.SubprocessError) as error:
                evidence = {"status": "failed", "reason": str(error)}
            results[name] = {"rtl_output_packets": replay.packets - packets_before,
                             "rtl_handshake_cycles": replay.cycles - cycles_before, **evidence}
            print(f"{name}: {evidence.get('reason', evidence['status'])}", flush=True)
    files = ("stream_framer.sv", "stream_framer_replay.cpp", "interop.py", "rtmp_fixture.py")
    report = {"schema_version": 1, "source_fps": FPS, "endpoint_fixture": "24-frame H.264 synthetic clip",
              "tools": {"verilator": model_version(verilator_command(args, "--version")),
                        "ffmpeg": model_version([args.ffmpeg, "-version"])}, "results": results,
              "source_sha256": {name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                for name in files}}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return int(any(result["status"] == "failed" for result in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
