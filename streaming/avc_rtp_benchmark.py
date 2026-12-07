"""Verify the Verilator AVC FU-A packetizer against exact packets and a stock RTP receiver."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import random
import struct
import tempfile

from benchmark import model_version
from interop import (FPS, FRAMES, decoded_hashes, h264_access_units, make_source, preserved,
                     rtp_h264_payloads, udp_receive)
from test import HERE, build_model, verilator_command

from codec_controls import check
from native_codec_controls import synthesize


TOP = "avc_rtp_packetizer"
RTL = (HERE / "stream_framer.sv", HERE / f"{TOP}.sv")
TB = HERE / f"{TOP}_tb.cpp"
TIME = HERE / "verilator_time.cpp"
CLOCKS = (100, 200)
SSRC = 0x4ad31000


def reference(units, max_payload, path):
    sequence = 65525
    total_nals, source_bytes = 0, 0
    groups = []
    with path.open("wb") as output:
        for frame, unit in enumerate(units):
            packets = []
            timestamp = frame * 3000 + 90000
            for index, nal in enumerate(unit):
                marker = index + 1 == len(unit)
                output.write(struct.pack("<IIIII", len(nal), timestamp, SSRC, sequence, 96 | (marker << 8)))
                output.write(nal)
                source_bytes += len(nal)
                total_nals += 1
                payloads = list(rtp_h264_payloads([nal], max_payload))
                for fragment, body in enumerate(payloads):
                    final = marker and fragment + 1 == len(payloads)
                    header = struct.pack(">BBHII", 0x80, 96 | (final << 7), sequence, timestamp, SSRC)
                    packets.append(header + body)
                    sequence = (sequence + 1) & 65535
            groups.append(packets)
    return groups, total_nals, source_bytes


def directed(max_payload):
    rng = random.Random(9124)
    lengths = (1, 2, max_payload - 1, max_payload, max_payload + 1,
               2 * (max_payload - 2) + 1, 2 * (max_payload - 2) + 2, 15000)
    return [[bytes((0x61,)) + rng.randbytes(length - 1) for length in lengths[:4]],
            [bytes((0x65,)) + rng.randbytes(length - 1) for length in lengths[4:]]]


def replay(model, directory, units, max_payload):
    directory.mkdir()
    source, output = directory / "nal.bin", directory / "packets.bin"
    expected, nals, source_bytes = reference(units, max_payload, source)
    nal_count, packet_count, byte_count, cycles, worst_nal = map(int, check([str(model), str(source), str(output)]).split())
    if (nal_count != nals or packet_count != sum(map(len, expected)) or
            byte_count != sum(len(packet) for group in expected for packet in group)):
        raise ValueError("wrong AVC NAL, RTP packet or RTP byte count")
    buffer = output.read_bytes()
    offset = 0
    actual = []
    for group in expected:
        packets = []
        for packet in group:
            size, = struct.unpack_from("<I", buffer, offset)
            offset += 4
            observed = buffer[offset:offset + size]
            if observed != packet:
                raise ValueError(f"AVC RTP header or payload mismatch at packet byte offset {offset}")
            packets.append(observed)
            offset += size
        actual.append(packets)
    if offset != len(buffer):
        raise ValueError("unexpected trailing AVC RTP packets")
    return {"exact_packets": packet_count, "input_nals": nals, "input_nal_bytes": source_bytes,
            "rtp_bytes": byte_count, "cycles": cycles, "worst_nal_cycles": worst_nal,
            "rtp_bytes_per_cycle": round(byte_count / cycles, 6),
            "rtp_mbps_at_assumed_clock": {clock: round(8 * clock * byte_count / cycles, 3) for clock in CLOCKS},
            "rtl_wire_sha256_with_packet_lengths": hashlib.sha256(buffer).hexdigest()}, actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--yosys", help="Yosys with the Slang SystemVerilog frontend")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = []
    with tempfile.TemporaryDirectory(prefix="transcodium-avc-rtp-") as temp:
        root = Path(temp)
        source = make_source(args, root)
        units, parameters = h264_access_units(args, root, source)
        fmtp = "packetization-mode=1;sprop-parameter-sets=" + ",".join(
            base64.b64encode(parameters[kind]).decode("ascii") for kind in (7, 8))
        for max_payload in (256, 1100):
            directory = root / str(max_payload)
            directory.mkdir()
            model = build_model(args, TOP, [*RTL, TB, TIME], directory,
                                ("-Wno-PINCONNECTEMPTY", f"-GMAX_PAYLOAD={max_payload}"))
            edges, _ = replay(model, directory / "directed", directed(max_payload), max_payload)
            media, groups = replay(model, directory / "media", units * 2 + units[:3], max_payload)
            result = {"max_rtp_payload_bytes": max_payload, "directed": edges, "media": media}
            if max_payload == 1100:
                received = udp_receive(args, directory, groups, "H264", fmtp, FRAMES, "yuv420p")
                result["stock_receiver"] = preserved(decoded_hashes(args, ["-i", str(source)]), received)
            if args.yosys:
                result["generic_synthesis"] = synthesize(args, directory / "synth", TOP, RTL,
                                                          (f"MAX_PAYLOAD={max_payload}",))
            results.append(result)
            print(f"{max_payload}-byte cap: {media['exact_packets']} exact H.264 RTP packets", flush=True)
    versions = {"verilator": model_version(verilator_command(args, "--version")),
                "ffmpeg": model_version([args.ffmpeg, "-version"])}
    if args.yosys:
        versions["yosys"] = model_version([args.yosys, "-V"])
    report = {"schema_version": 1, "profile": "RFC 6184 single-NAL and FU-A, packetization mode 1",
              "offered_fps": FPS, "clock_scenarios_mhz": CLOCKS, "tools": versions, "results": results,
              "source_sha256": {path.name: hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                for path in (*RTL, TB, TIME, Path(__file__), HERE / "interop.py")}}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
