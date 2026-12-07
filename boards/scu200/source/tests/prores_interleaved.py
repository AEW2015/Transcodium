"""Prepare and verify paired ProRes and AV1 playlists for the two-core images."""

import argparse
from contextlib import ExitStack
import csv
import hashlib
from itertools import zip_longest
import json
import math
from pathlib import Path
import tempfile

from check_hd import HEIGHT, SIZE, WIDTH, continuous_reference
import spatial_hd_model
import spatial_model
from verify import capture_metrics, decoded_hashes, require_equal


def reference(scaled, count, level_41=False):
    picture_means = [
        spatial_hd_model.means_of(scaled[offset:offset + SIZE])
        for offset in range(0, len(scaled), SIZE)
    ]
    pictures, _, _ = continuous_reference(spatial_model, spatial_hd_model.flatten,
                                          picture_means, count)
    if not level_41:
        return pictures
    adjusted = {}
    for index, (packet, hashes, key) in enumerate(pictures):
        if key:
            if packet not in adjusted:
                if packet[:8] != bytes.fromhex("12000a0b00000042"):
                    raise ValueError("Unexpected AV1 sequence header layout")
                adjusted[packet] = packet[:7] + b"\x4a" + packet[8:]
            pictures[index] = adjusted[packet], hashes, key
    return pictures


def stripe_pair(first, second, weighted):
    def chunks(picture):
        for offset in range(0, len(picture), 32):
            yield picture[offset:offset + 32].ljust(32, b"\0")

    if weighted:
        counts = [(len(picture) + 31) // 32 for picture in (first, second)]
        remaining = counts.copy()
        streams = [chunks(first), chunks(second)]
        words = []
        progress = 0
        while any(remaining):
            port = int(not remaining[0] or (progress > 0 and remaining[1] != 0))
            words.append(next(streams[port]))
            remaining[port] -= 1
            progress += counts[1] if port == 0 else -counts[0]
    else:
        words = (word for pair in zip_longest(chunks(first), chunks(second), fillvalue=b"") for word in pair)
    header = b"pair" + len(first).to_bytes(4, "little") + len(second).to_bytes(4, "little")
    return (header + bytes([weighted])).ljust(32, b"\0") + b"".join(words)


def prepare(fixtures, output, pair_batches, stripe_pairs, weighted_stripes, pictures_per_stream,
            level_41):
    pair_batches = pair_batches or stripe_pairs
    streams = len(fixtures)
    pictures_per_job = 2 if pair_batches else 1
    groups = streams // pictures_per_job
    # The two-context simulation reuses both DMA descriptors on its short input.
    output_pictures = 4 if groups == 1 and pictures_per_stream == 2 else pictures_per_stream
    jobs = groups * output_pictures
    output.mkdir(parents=True, exist_ok=True)
    (output / "fixture").mkdir()
    inputs = []
    references = []
    for port, fixture in enumerate(fixtures):
        manifest = json.loads((fixture / "manifest.json").read_text())
        source = fixture / "input.bin"
        payload = (source if source.exists() else fixture / "input.icpf").read_bytes()
        if (manifest["input_codec"] != "prores" or
                hashlib.sha256(payload).hexdigest() != manifest["input_sha256"]):
            raise ValueError(f"Port {port} fixture has the wrong codec or digest")
        units = manifest["access_units"][:pictures_per_stream]
        with (fixture / "scaled.nv12").open("rb") as pixels:
            scaled = pixels.read(pictures_per_stream * SIZE)
        if len(units) != pictures_per_stream or len(scaled) != pictures_per_stream * SIZE:
            raise ValueError(f"Each fixture needs {pictures_per_stream} pictures and scaled references")
        packets = []
        for unit in units:
            start, size = unit["offset"], unit["size"]
            if start < 0 or size < 1 or start + size > len(payload):
                raise ValueError(f"Port {port} fixture has an invalid packet extent")
            packets.append(payload[start:start + size])
        inputs.append(packets)
        references.append(reference(scaled, output_pictures, level_41))
        (output / f"scaled-{port}.nv12").write_bytes(scaled)

    payload = bytearray()
    units = []
    with (output / "frames.csv").open("w", newline="") as table, (output / "reference.obu").open("wb") as av1:
        writer = csv.writer(table)
        writer.writerow(("index", "input_bytes", "output_bytes", "input_cycle", "keyframe", "unused0", "unused1"))
        for index in range(jobs):
            picture, group = divmod(index, groups)
            port = group * pictures_per_job
            phase = picture % pictures_per_stream
            encoded, _, key = references[port][picture]
            if pair_batches:
                first, second = inputs[port][phase], inputs[port + 1][phase]
                compressed = (stripe_pair(first, second, weighted_stripes) if stripe_pairs
                              else first + bytes(-len(first) % 32) + second)
                encoded += references[port + 1][picture][0]
            else:
                compressed = inputs[port][phase]
            if len(compressed) > 4 * 1024 * 1024:
                raise ValueError(f"Job {index} exceeds the 4 MiB SCU200 input slot")
            (output / "fixture" / f"packet-{index:02}.icpf").write_bytes(compressed)
            unit = {"offset": len(payload), "size": len(compressed), "pts": index}
            if pair_batches:
                unit["picture_sizes"] = [len(first), len(second)]
            units.append(unit)
            payload.extend(compressed)
            av1.write(encoded)
            writer.writerow((index, len(compressed), len(encoded), 0, int(key), 0, 0))
    (output / "input.bin").write_bytes(payload)
    manifest = {
        "schema": 1, "input_codec": "prores", "input_sha256": hashlib.sha256(payload).hexdigest(),
        "time_base": [1, 30], "pictures_per_job": pictures_per_job,
        "stripe_bytes": 32 if stripe_pairs else 0, "access_units": units,
    }
    if streams == 4:
        manifest["streams"] = streams
    if level_41:
        manifest["av1_level_41"] = True
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def cadence_by_group(path, groups, paced):
    """Read completion cadence without keeping a second copy of the capture table."""
    reports = [{} for _ in range(groups)]
    first_steady = [None] * groups
    with path.open(newline="") as table:
        for index, row in enumerate(csv.DictReader(table)):
            picture, group = divmod(index, groups)
            completion = int(row["complete_ns"])
            report = reports[group]
            if paced:
                latency = completion - int(row["deadline_ns"])
                report["max_release_to_completion_ms"] = max(
                    report.get("max_release_to_completion_ms", 0), latency / 1e6)
                report["missed_100ms_playout_deadlines"] = (
                    report.get("missed_100ms_playout_deadlines", 0) + (latency > 100_000_000))
            if picture == 2:
                first_steady[group] = completion, latency if paced else None
            elif picture >= 3:
                start, start_latency = first_steady[group]
                report["steady_fps"] = (picture - 2) * 1e9 / (completion - start)
                if paced:
                    report["steady_backlog_growth_ms"] = (latency - start_latency) / 1e6
    return reports


def verify(prepared, output, av1, capture, stock_prefix=None, minimum_fps=None):
    output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((prepared / "manifest.json").read_text())
    pictures_per_job = manifest.get("pictures_per_job", 1)
    stream_count = manifest.get("streams", 2)
    if (stream_count, pictures_per_job) not in ((2, 1), (2, 2), (4, 2)):
        raise ValueError("Unexpected stream count or picture grouping")
    groups = stream_count // pictures_per_job
    source_jobs = len(manifest["access_units"])
    if capture:
        run = json.loads((capture / "run.json").read_text())
        if (run["input_sha256"] != manifest["input_sha256"] or run["source_frames"] != source_jobs
                or run["input_codec"] != "prores"):
            raise ValueError("Capture metadata does not match the prepared playlists")
        jobs = run["frames"]
        if minimum_fps is not None and not run["paced"]:
            raise ValueError("The cadence gate requires a paced capture")
    else:
        jobs = source_jobs
    if jobs < 2 * groups or jobs % groups:
        raise ValueError("Capture needs at least two pictures per stream and a complete round of jobs")
    frames_per_stream = jobs // groups
    frames = frames_per_stream * stream_count
    stock_frames = min(stock_prefix, frames_per_stream) if stock_prefix else frames_per_stream
    level_41 = manifest.get("av1_level_41", False)
    streams = [reference((prepared / f"scaled-{port}.nv12").read_bytes(), frames_per_stream, level_41)
               for port in range(stream_count)]
    packet_records = []
    captured_bytes = [0] * stream_count
    file_label = "stream" if stock_frames == frames_per_stream else "prefix"
    paths = [output / f"{file_label}-{port}.obu" for port in range(stream_count)]
    with tempfile.TemporaryDirectory(dir=output) as staging:
        pending = [Path(staging) / path.name for path in paths]
        with ExitStack() as files:
            source = files.enter_context(av1.open("rb"))
            captures = [files.enter_context(path.open("wb")) for path in pending]
            for index in range(jobs):
                picture, group = divmod(index, groups)
                first = group * pictures_per_job
                job_bytes = 0
                for port in range(first, first + pictures_per_job):
                    packet, _, _ = streams[port][picture]
                    captured = source.read(len(packet))
                    if captured != packet:
                        raise ValueError(f"AV1 differs from the model at port {port} picture {picture}")
                    if picture < stock_frames:
                        captures[port].write(captured)
                    captured_bytes[port] += len(packet)
                    job_bytes += len(packet)
                packet_records.append((job_bytes, streams[first][picture][2]))
            if source.read(1):
                raise ValueError("AV1 output has extra bytes")
        for staged, path in zip(pending, paths):
            staged.replace(path)

    decoders = ["libdav1d", "libaom-av1"]
    result = {"frames": frames, "frames_per_stream": frames_per_stream, "jobs": jobs, "decoders": decoders}
    if stock_prefix:
        result["stock_decoded_frames_per_stream"] = stock_frames
    if capture:
        timestamps = [{"pts": run["first_pts"] + index} for index in range(jobs)]
        source_units = manifest["access_units"]
        if run.get("live_prores_pair_packing"):
            source_units = [
                {"size": 32 + sum((length + 31) & ~31 for length in unit["picture_sizes"])}
                for unit in source_units
            ]
        packets = capture / "packets.csv"
        result["timing"] = capture_metrics(packets, timestamps, av1.stat().st_size,
                                          source_units, packet_records, run["pace_fps"] or 30)
        cadence = cadence_by_group(packets, groups, run["paced"])
    result["streams"] = []
    for port, (stream, path) in enumerate(zip(streams, paths)):
        for decoder in decoders:
            require_equal(decoded_hashes(path, decoder, WIDTH, HEIGHT),
                          [hashes for _, hashes, _ in stream[:stock_frames]], decoder)
        report = {"bytes": captured_bytes[port], "keyframes": sum(key for _, _, key in stream)}
        if capture:
            report.update(cadence[port // pictures_per_job])
        result["streams"].append(report)
    result["result"] = "PASS"
    if minimum_fps is not None:
        gate_passed = all(stream.get("steady_fps", 0) >= minimum_fps and
                          stream["missed_100ms_playout_deadlines"] == 0
                          for stream in result["streams"])
        result["cadence_gate"] = {"result": "PASS" if gate_passed else "FAIL",
                                  "minimum_fps_per_stream": minimum_fps,
                                  "maximum_100ms_misses_per_stream": 0}
    (output / "verification.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"PRORES_INTERLEAVED_DECODE_PASS frames={frames} streams={stream_count}")
    if minimum_fps is not None and not gate_passed:
        raise SystemExit(f"Capture missed the cadence gate. See {output / 'verification.json'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("prepare")
    generate.add_argument("fixtures", type=Path, nargs="+")
    generate.add_argument("output", type=Path)
    generate.add_argument("--pictures", type=int, default=2, help="source pictures per stream")
    packing = generate.add_mutually_exclusive_group()
    packing.add_argument("--pair-batches", action="store_true", help="put both streams' pictures in each job")
    packing.add_argument("--stripe-pairs", action="store_true", help="interleave 32-byte chunks from both pictures")
    generate.add_argument("--weighted-stripes", action="store_true", help="space chunks according to the two packet lengths")
    generate.add_argument("--level-41", action="store_true", help="expect Level 4.1 from the dual striped image")
    check = commands.add_parser("verify")
    check.add_argument("prepared", type=Path)
    check.add_argument("output", type=Path)
    check.add_argument("--stock-prefix", type=int, help="stock-decode this many initial pictures per stream")
    check.add_argument("--minimum-fps", type=float, help="require this steady fps per stream and zero 100 ms misses")
    inputs = check.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--av1", type=Path, help="four-picture pin simulation output")
    inputs.add_argument("--capture", type=Path, help="native capture directory")
    args = parser.parse_args()
    if args.command == "prepare":
        if args.weighted_stripes and not args.stripe_pairs:
            parser.error("--weighted-stripes requires --stripe-pairs")
        if len(args.fixtures) not in (2, 4) or len(args.fixtures) == 4 and not (args.stripe_pairs or args.pair_batches):
            parser.error("Supply two stream fixtures, or four fixtures with a paired input format")
        if args.pictures < 2:
            parser.error("--pictures requires at least two pictures per stream")
        if args.level_41 and (len(args.fixtures) != 2 or not (args.stripe_pairs or args.pair_batches)):
            parser.error("--level-41 requires two fixtures and paired input")
        prepare(args.fixtures, args.output, args.pair_batches, args.stripe_pairs, args.weighted_stripes,
                args.pictures, args.level_41)
    else:
        if args.stock_prefix is not None and args.stock_prefix < 1:
            parser.error("--stock-prefix requires a positive number of pictures")
        if args.minimum_fps is not None and (not args.capture or
                not math.isfinite(args.minimum_fps) or args.minimum_fps <= 0):
            parser.error("--minimum-fps requires a positive finite rate and --capture")
        av1 = args.av1 if args.av1 else args.capture / "capture.obu"
        verify(args.prepared, args.output, av1, args.capture, args.stock_prefix, args.minimum_fps)


if __name__ == "__main__":
    main()
