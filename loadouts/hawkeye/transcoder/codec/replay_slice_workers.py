#!/usr/bin/env python3
"""Assign whole ProRes slices to two private entropy-model instances and merge coefficients."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

import numpy as np

from replay_prores import digest, replace


def observe(harness):
    text = harness.read_text()
    text = replace(text, "std::mt19937& rng, Counts& totals)", "std::mt19937& rng, Counts& totals, std::ostream& captured)")
    text = replace(text, "    submit(dut, trial.log2_blocks);", """    auto word = [&](unsigned value) {
        captured.put(char(value & 255));
        captured.put(char((value >> 8) & 255));
    };
    if (!stalled) {
        word(trial.group);
        word(trial.expected.size());
    }
    submit(dut, trial.log2_blocks);""")
    text = replace(text, "            if (dut.coeff_ready) {", """            if (dut.coeff_ready) {
                if (!stalled) {
                    word(visible.first);
                    word(static_cast<uint16_t>(visible.second));
                }""")
    text = replace(text, '    require(argc == 2, "usage: Vprores_coefficients vectors.bin");', """    require(argc == 3, "usage: Vprores_coefficients vectors.bin captured.bin");
    std::ofstream captured(argv[2], std::ios::binary);
    require(captured.good(), "could not open coefficient capture");""")
    return replace(text, "replay(dut, trial, stalled, rng, counts[trial.group]);",
                   "replay(dut, trial, stalled, rng, counts[trial.group], captured);")


def hardware_block(data, blocks, oracle):
    coeffs = oracle.decode_coefficients(data, blocks)
    flat = coeffs.reshape(blocks, 64)[:, oracle.SCAN_TO_RASTER].T.ravel()
    nonzero = flat != 0
    nonzero[:blocks] = True
    indexes = np.flatnonzero(nonzero)
    events = np.empty(indexes.size, dtype=oracle.EVENT_DTYPE)
    events["position"] = indexes
    events["coefficient"] = flat[indexes]
    return len(events), events.tobytes()


def dispatch(fixtures, out, oracle):
    slices = {}
    next_group = 0
    expected = sha256()
    frame_info = []
    with (out / "worker-0.bin").open("wb") as first, (out / "worker-1.bin").open("wb") as second:
        workers = (first, second)
        for picture, fixture in enumerate(fixtures):
            manifest = json.loads((fixture / "manifest.json").read_text())
            path = fixture / "input.prores"
            row = manifest["packets"][0]
            if digest(path) != manifest["sha256"][path.name]:
                raise ValueError(f"Unexpected compressed input at {fixture}")
            with path.open("rb") as stream:
                stream.seek(row["offset"])
                compressed = memoryview(stream.read(row["bytes"]))
            if sha256(compressed).hexdigest() != row["sha256"]:
                raise ValueError(f"Unexpected first picture at {fixture}")
            frame = oracle.parse_frame(compressed)
            assigned = [0, 0]
            frame_info.append({"fixture": str(fixture), "packet_sha256": row["sha256"], "pts": row["pts"],
                               "packet_bytes": row["bytes"], "slices": len(frame.slices)})
            raster = sorted(frame.slices, key=lambda part: (part.mb_y, part.mb_x))
            for part in raster:
                payload_bytes = sum(size for _, size in part.planes)
                worker = int(assigned[1] < assigned[0])
                assigned[worker] += payload_bytes
                ident = next_group
                next_group += 1
                if ident >= 65536:
                    raise ValueError("Coefficient vector group does not fit the donor format")
                coords = (picture, part.mb_y, part.mb_x)
                slices[ident] = {"coordinates": coords, "worker": worker, "macroblocks": part.macroblocks,
                                 "entropy_payload_bytes": payload_bytes}
                for block_scale, (start, size) in zip((4, 2, 2), part.planes, strict=True):
                    count = part.macroblocks * block_scale
                    component = compressed[start:start + size]
                    event_count, events = hardware_block(component, count, oracle)
                    oracle.write_trial(workers[worker], ident, count.bit_length() - 1, 0, component, events, event_count)
                    expected.update(struct.pack("<HH", ident, event_count))
                    expected.update(events)
    return slices, frame_info, expected.hexdigest()


def measurement(out, binary, worker):
    capture = out / f"worker-{worker}-received.bin"
    run = [binary, out / f"worker-{worker}.bin", capture]
    log = out / f"worker-{worker}.log"
    with log.open("wb") as stream:
        subprocess.run(run, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=900)
    lines = [list(map(int, line.split())) for line in log.read_text().splitlines()]
    return run, capture, lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("fixtures", type=Path, nargs="+")
    parser.add_argument("--donor", type=Path, required=True)
    parser.add_argument("--verilator", type=Path, required=True)
    args = parser.parse_args()
    donor, out, verilator = (p.resolve() for p in (args.donor, args.out, args.verilator))
    out.mkdir(parents=True)
    sys.path.insert(0, str(donor / "verify"))
    import prores_coefficients_replay as oracle

    slices, frame_info, expected = dispatch([path.resolve() for path in args.fixtures], out, oracle)
    original = donor / "verify/prores_coefficients_tb.cpp"
    source = out / original.name
    source.write_text(observe(original))
    rtl = donor / "work/prores/entropy-prefix-trial/rtl/prores_coefficients_paired.sv"
    model = out / "obj"
    build = [verilator, "--assert", "--cc", "--exe", "--build", "-j", "1", "--Mdir", model,
             "--top-module", "prores_coefficients", rtl, source]
    env = dict(os.environ)
    share = verilator.parents[1] / "share/verilator"
    if share.is_dir():
        env.setdefault("VERILATOR_ROOT", str(share))
        env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("wb") as log:
        subprocess.run(build, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)

    binary = model / "Vprores_coefficients"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda worker: measurement(out, binary, worker), range(2)))
    commands = [list(map(str, build))]
    merged = {}
    for owner, (command, capture, lines) in enumerate(results):
        commands.append(list(map(str, command)))
        for stalled, group, planes, words, events, cycles, longest, hold in lines:
            if slices[group]["worker"] != owner or planes != 3:
                raise ValueError(f"Worker {owner} did not receive one complete three-component slice")
            slices[group]["stalled" if stalled else "continuous"] = {
                "component_words": words, "coefficient_events": events, "cycles": cycles,
                "longest_component_cycles": longest, "backpressure_cycles": hold,
            }
        with capture.open("rb") as stream:
            while record := stream.read(4):
                ident, count = struct.unpack("<HH", record)
                payload = stream.read(4 * count)
                if len(payload) != 4 * count or slices[ident]["worker"] != owner:
                    raise ValueError(f"Incomplete or cross-worker coefficient record in group {ident}")
                merged.setdefault(ident, []).append(record + payload)
    result = sha256()
    cycles = {}
    for ident in sorted(merged, key=lambda ident: slices[ident]["coordinates"]):
        if len(merged[ident]) != 3:
            raise ValueError(f"Missing component in merged slice {ident}")
        for component in merged[ident]:
            result.update(component)
        row = slices[ident]
        per_picture = cycles.setdefault(row["coordinates"][0], {"continuous": [0, 0], "stalled": [0, 0]})
        for mode in per_picture:
            per_picture[mode][row["worker"]] += row[mode]["cycles"] + 1
    if len(merged) != len(slices) or result.hexdigest() != expected:
        raise ValueError("Reassembled coefficient stream differs from the serial coordinate-order oracle")
    for i, frame in enumerate(frame_info):
        frame["cycles"] = {mode: {"per_worker": values, "serial_work": sum(values), "ideal_two_worker_work": max(values)}
                           for mode, values in cycles[i].items()}
    (out / "result.json").write_text(json.dumps({
        "scope": "Two private Verilated paired-entropy cores; ideal dispatch with offline coefficient merge",
        "model_sha256": digest(binary), "source_sha256": digest(rtl), "coefficient_stream_sha256": expected,
        "commands": commands, "pictures": frame_info, "slices": slices,
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
