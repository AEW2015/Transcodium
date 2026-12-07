"""Check exact SRT media delivery through controlled local UDP impairments."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import heapq
import json
from pathlib import Path
import select
import socket
import struct
import subprocess
import tempfile
import threading
import time

from interop import (FPS, FRAMES, HOST, Replay, decoded_hashes, free_udp_port, make_source, preserved, srt_payload)
from benchmark import model_version
from test import HERE, verilator_command
from codec_controls import ffmpeg


@dataclass(frozen=True)
class LinkProfile:
    name: str
    drop_every: int = 0
    delay_every: int = 0
    delay_ms: int = 0


PROFILES = (LinkProfile("local_control"), LinkProfile("loss_and_reordering", 11, 7, 24))


class Proxy:
    def __init__(self, server, destination, profile):
        self.socket = server
        self.destination = HOST, destination
        self.profile = profile
        self.stop = threading.Event()
        self.peer = None
        self.delayed = []
        self.data_seen = set()
        self.dropped = set()
        self.recovered = set()
        self.data_datagrams = 0
        self.control_to_listener = 0
        self.control_to_caller = 0
        self.delayed_datagrams = 0
        self.forwarded_after_delay = 0
        self.overtaking_datagrams = 0
        self.socket_resets = 0

    def run(self):
        while not self.stop.is_set():
            now = time.perf_counter()
            while self.delayed and self.delayed[0][0] <= now:
                _, _, packet = heapq.heappop(self.delayed)
                self.socket.sendto(packet, self.destination)
                self.forwarded_after_delay += 1
            wait = min(0.015, max(0, self.delayed[0][0] - now)) if self.delayed else 0.015
            if not select.select([self.socket], [], [], wait)[0]:
                continue
            try:
                packet, sender = self.socket.recvfrom(65536)
            except ConnectionResetError:
                # Windows surfaces local UDP ICMP failures when the peer closes.
                self.socket_resets += 1
                continue
            if len(packet) < 16:
                raise ValueError("short datagram at the SRT fixture boundary")
            sequence, = struct.unpack_from(">I", packet)
            if sender == self.destination:
                if self.peer is not None:
                    self.control_to_caller += bool(sequence & 0x80000000)
                    self.socket.sendto(packet, self.peer)
                continue
            if self.peer is None:
                self.peer = sender
            if sender != self.peer:
                raise ValueError("more than one source reached an isolated SRT relay")
            if sequence & 0x80000000:
                self.control_to_listener += 1
                self.socket.sendto(packet, self.destination)
                continue
            self.data_datagrams += 1
            retransmission = sequence in self.data_seen
            self.data_seen.add(sequence)
            if retransmission and sequence in self.dropped:
                self.recovered.add(sequence)
            if not retransmission:
                index = len(self.data_seen)
                if self.profile.drop_every and index % self.profile.drop_every == 0:
                    self.dropped.add(sequence)
                    continue
                if self.profile.delay_every and index % self.profile.delay_every == 0:
                    self.delayed_datagrams += 1
                    deadline = time.perf_counter() + self.profile.delay_ms / 1000
                    heapq.heappush(self.delayed, (deadline, self.delayed_datagrams, packet))
                    continue
                if self.delayed:
                    self.overtaking_datagrams += 1
            self.socket.sendto(packet, self.destination)

    def results(self):
        if not (self.data_seen and self.control_to_listener and self.control_to_caller):
            raise ValueError("SRT proxy did not observe both directions and media")
        if self.profile.drop_every and (not self.dropped or self.recovered != self.dropped):
            raise ValueError("at least one intentionally dropped sequence was not retransmitted")
        if self.profile.delay_every and not (self.forwarded_after_delay and self.overtaking_datagrams):
            raise ValueError("SRT proxy did not exercise packet delay")
        return {"unique_data_datagrams": len(self.data_seen), "received_data_datagrams": self.data_datagrams,
                "retransmitted_datagrams_for_dropped_sequences": len(self.recovered),
                "dropped_first_transmissions": len(self.dropped), "delayed_datagrams": self.delayed_datagrams,
                "forwarded_after_delay": self.forwarded_after_delay,
                "datagrams_forwarded_ahead_of_delayed_packets": self.overtaking_datagrams,
                "socket_reset_notifications": self.socket_resets,
                "control_to_listener": self.control_to_listener, "control_to_caller": self.control_to_caller}


@contextmanager
def relay(destination, profile):
    with (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server,
          ThreadPoolExecutor(max_workers=1) as pool):
        server.bind((HOST, 0))
        proxy = Proxy(server, destination, profile)
        worker = pool.submit(proxy.run)
        try:
            yield server.getsockname()[1], proxy
        finally:
            proxy.stop.set()
            worker.result(timeout=2)


def native_transfer(args, wire, received, port, caller_port):
    source = received.with_name("payload.ts")
    source.write_bytes(wire)
    listener = f"srt://{HOST}:{port}?mode=listener&transtype=file&nakreport=1&timeout=6000000"
    caller = f"srt://{HOST}:{caller_port}?mode=caller&transtype=file&payloadsize=1316"
    sink = ffmpeg(args.ffmpeg) + ["-f", "data", "-raw_packet_size", "1316", "-i", listener,
                                 "-map", "0:0", "-c", "copy", "-fs", str(len(wire)), "-f", "data", str(received)]
    start = time.perf_counter()
    with subprocess.Popen(sink, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as receiver:
        try:
            time.sleep(0.35)
            upload = subprocess.run([args.srt_send, "-chunk:1316", f"file:///./{source.name}", caller],
                                    cwd=source.parent, capture_output=True, text=True, errors="replace", timeout=12)
            if upload.returncode or "File sent" not in upload.stderr:
                raise ValueError(f"SRT sender failed: {upload.stderr.strip()} {upload.stdout.strip()}")
            _, errors = receiver.communicate(timeout=8)
        finally:
            if receiver.poll() is None:
                receiver.kill()
                receiver.wait()
    if upload.returncode or not received.is_file() or received.read_bytes() != wire:
        seen = received.stat().st_size if received.is_file() else 0
        raise ValueError(f"native SRT sent to a receiver with {seen}/{len(wire)} bytes; "
                         f"sender: {upload.stderr.strip()}; receiver: {errors.decode(errors='replace').strip()}")
    return time.perf_counter() - start


def transfer(args, lane, profile, port, directory, reference, wire):
    directory = directory / f"lane-{lane}"
    directory.mkdir()
    received = directory / "received.ts"
    with relay(port, profile) as (caller_port, proxy):
        try:
            elapsed = native_transfer(args, wire, received, port, caller_port)
        except (RuntimeError, OSError, ValueError) as error:
            raise ValueError(f"{error}; UDP relay saw {len(proxy.data_seen)} data sequences, "
                             f"dropped {len(proxy.dropped)}, recovered {len(proxy.recovered)}") from error
    decoded = decoded_hashes(args, ["-i", str(received)])
    evidence = preserved(reference, decoded)
    return {"lane": lane, "exact_bytes": len(wire), "transport_sha256": hashlib.sha256(wire).hexdigest(),
            "transfer_wall_seconds_including_start_and_drain": round(elapsed, 6), **proxy.results(), **evidence}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--srt-send", default="srt-file-transmit", help="Haivision SRT file transfer program")
    parser.add_argument("--streams", type=int, nargs="+", choices=(1, 2, 4), default=[1, 2, 4])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = []
    with tempfile.TemporaryDirectory(prefix="transcodium-srt-resilience-") as temp:
        root = Path(temp)
        replay = Replay(args, root / "build")
        sources = []
        for lane in range(max(args.streams)):
            directory = root / f"media-{lane}"
            directory.mkdir()
            source = make_source(args, directory, hue=lane * 53)
            baseline, wire = srt_payload(args, replay, directory, source)
            reference = decoded_hashes(args, ["-i", str(baseline)])
            sources.append((reference, wire))
        if len({hashlib.sha256(wire).digest() for _, wire in sources}) != len(sources):
            raise ValueError("sources are not independently distinguishable")
        for profile in PROFILES:
            for count in args.streams:
                directory = root / f"{profile.name}-{count}"
                directory.mkdir()
                ports = set()
                while len(ports) < count:
                    ports.add(free_udp_port())
                start = time.perf_counter()
                with ThreadPoolExecutor(max_workers=count) as pool:
                    jobs = [pool.submit(transfer, args, lane, profile, port, directory, *sources[lane])
                            for lane, port in enumerate(sorted(ports))]
                    evidence = [job.result() for job in jobs]
                results.append({"profile": profile.name, "streams": count,
                                "wall_seconds_including_decode": round(time.perf_counter() - start, 6),
                                "drop_first_every_nth_unique_data_packet": profile.drop_every,
                                "delay_every_nth_unique_data_packet": profile.delay_every,
                                "added_delay_ms": profile.delay_ms, "lanes": evidence})
                print(f"{profile.name}: {count} stream(s) recovered all transport bytes and frames", flush=True)
    report = {"schema_version": 1, "srt_mode": "file", "source_fps": FPS, "frames_per_stream": FRAMES,
              "size": [352, 288], "rtl_packets": replay.packets, "rtl_handshake_cycles": replay.cycles,
              "tools": {"verilator": model_version(verilator_command(args, "--version")),
                        "ffmpeg": model_version([args.ffmpeg, "-version"]),
                        "srt_sender": subprocess.check_output([args.srt_send, "-version"], text=True,
                                                              stderr=subprocess.STDOUT).strip().splitlines()},
              "runs": results,
              "source_sha256": {name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                for name in ("srt_resilience.py", "interop.py", "stream_framer.sv",
                                             "stream_framer_replay.cpp")}}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
