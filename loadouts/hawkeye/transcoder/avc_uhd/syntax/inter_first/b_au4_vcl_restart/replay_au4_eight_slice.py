#!/usr/bin/env python3
"""Replay eight live original Sony AU4 slice decoders against ordered reference memory."""

from argparse import ArgumentParser
from bisect import bisect_right
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from replay_au4_complete import LAST, RESULT as SERIAL_RESULT, planar_sha256
from replay_au4_packed_reference import HERE, MB_TAGS, build, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, sparse_top
from replay_au4_shared_ddr import BUDGET
from replay_au4_vcl5_through_next_row import capture_intra
from replay_au4_vcl7_complete import MOTION, RESULT as VCL7_RESULT
from stage_au4_eight_slice import BUS, ENTRY, driver, intra, raster, write_bus
from stage_au4_shared_ddr import MONITOR, monitor
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY
from stage_au4_vcl7_l1_direct import entropy, motion


BOUNDS = (0, 3840, 7920, 12000, 16080, 20160, 24240, 28320, LAST + 1)
LABELS = ("zero-gaps", "ordered-refills-with-syntax-stalls")
INPUTS = ("private-vectors.txt", "private-colocated.txt")
INTRAS = (16327, 27575, 28059)
MAIN_RESULT = "sony-b-au4-eight-slice-shared-ddr-model.json"
ARITHMETIC = {b"VCL_START", b"VCL_END", b"L0_GRID", b"INTER4", b"INTER_PREFIX", b"INTRA_PREFIX",
              b"INTRA", b"INTRA_EDGES", b"INTRA_READBACK", b"PRIOR_INTRA_CONTEXT", b"L1_READ"}
PREFIX = {b"MB0_END", b"DIRECT_END", b"FIRST_ROW_END"}
SERIAL_DIRECT_SHA256 = "9760c36456e14480f8c5cd27f1ae389a6e3c574daac4d444abb0bf7cb99ffba9"


def transcript(path):
    wanted = [[] for _ in BOUNDS[1:]]
    serial_boundaries = [0]
    address = 0
    for line in path.read_bytes().splitlines():
        tag, *fields = line.split()
        if tag in MB_TAGS:
            wanted[bisect_right(BOUNDS, address) - 1].append((b"MB", str(address).encode(), *fields[:6], fields[7]))
            address += 1
        elif tag in PREFIX:
            wanted[bisect_right(BOUNDS, address - 1) - 1].append((b"MB_END", *fields))
        elif tag in ARITHMETIC:
            mb = int(fields[0]) - (tag == b"INTRA_PREFIX")
            wanted[bisect_right(BOUNDS, mb) - 1].append((tag, *fields))
            if tag == b"INTRA":
                require(address == mb, "sealed intra appears at a different macroblock")
                address += 1
        elif tag.startswith(b"PACKED_") and tag.endswith(b"_CYCLES"):
            serial_boundaries.append(int(fields[0]))
        elif tag == b"VCL_TOTAL":
            serial_boundaries.append(int(fields[-1]))
    require(address == LAST + 1 and len(serial_boundaries) == len(BOUNDS), "sealed serial slice transcript is incomplete")
    return wanted, [end - start for start, end in zip(serial_boundaries[:-1], serial_boundaries[1:], strict=True)]


def evaluate(out, ordered, shared, serial, previous, stock, publication_delay=0):
    count = len(BOUNDS) - 1
    lane_records = [[] for _ in range(count)]
    totals, memory = {}, {}
    barrier, occupancy = None, None
    log = out / "model.log"
    for line in log.read_bytes().splitlines():
        tag, *values = line.split()
        if tag == b"LANE":
            lane = int(values[0])
            if values[1] == b"SLICE_TOTAL":
                require(lane not in totals, "duplicate slice completion")
                totals[lane] = list(map(int, values[2:]))
            else:
                lane_records[lane].append(tuple(values[1:]))
        elif tag == b"LANE_MEMORY":
            lane, *stats = map(int, values)
            require(lane not in memory, "duplicate per-lane DDR report")
            memory[lane] = stats
        elif tag == b"BARRIER":
            require(barrier is None, "duplicate full-picture barrier")
            barrier = list(map(int, values))
        elif tag == b"OCCUPANCY":
            require(occupancy is None, "duplicate global occupancy report")
            occupancy = list(map(int, values))
        else:
            require(False, f"unexpected replay trace {line[:160]!r}")
    require(len(totals) == len(memory) == count and barrier is not None and occupancy is not None, "incomplete lane or barrier statistics")
    cycles, commands, returns, peak, command_stalls, return_stalls, head_wait = barrier
    want_trace, serial_slice_cycles = transcript(serial / log.name)
    lane_data = []
    joined = out / "full-au4-macroblocks.i420"
    with joined.open("wb") as output, stock.open("rb") as reference:
        for i, (start, stop) in enumerate(zip(BOUNDS[:-1], BOUNDS[1:], strict=True)):
            trace = lane_records[i]
            require(trace == want_trace[i], f"VCL{i + 1} CABAC, reference/intra or macroblock transcript changed")
            first, last, clocks, reads, local_peak = totals[i]
            finished, addr_hash, issued, returned, peak_credit, waited = memory[i]
            data = (out / f"slice{i + 1}.i420").read_bytes()
            require((first, last) == (start, stop - 1) and clocks == finished,
                    f"VCL{i + 1} assigned span or completion timestamp changed")
            require(len(data) == (stop - start) * 384 and data == reference.read(len(data)),
                    f"VCL{i + 1} reconstruction differs from independent stock")
            require(reads == sum(int(row[-2]) for row in trace if row[0] == b"MB"),
                    f"VCL{i + 1} packed address count differs from its exact serial trace")
            if shared:
                require(issued == returned == reads and local_peak == peak_credit and 0 < peak_credit <= 4,
                        f"VCL{i + 1} tagged credit retirement changed")
            else:
                require(issued == returned == peak_credit == waited == 0, "isolated lane used shared DDR service")
                require(clocks == serial_slice_cycles[i] + bool(i), f"VCL{i + 1} isolated cycles drifted from serial")
            output.write(data)
            lane_data.append({"vcl": i + 1, "span": [start, stop], "cycles": clocks, "read_beats": reads,
                              "address_order_signature": addr_hash, "peak_lane_credits": local_peak,
                              "cycles_waiting_for_grant": waited, "stock_matched_i420_sha256": sha256(data).hexdigest()})
        require(not reference.read(1), "combined lanes did not cover full stock picture")
    actual_direct = (out / "au4-raster-direct.log").read_bytes().splitlines()
    expected_direct = (serial / "au4-raster-direct.log").read_bytes().splitlines()
    require(sorted(actual_direct) == sorted(expected_direct), "concurrent lanes changed signed or retained raster Direct candidates")
    require(cycles == max(row["cycles"] for row in lane_data) + publication_delay, "picture publication preceded the final slice or DDR drain")
    if shared:
        require(commands == returns == sum(row["read_beats"] for row in lane_data) and len(occupancy) == 33 and
                sum(occupancy) == cycles and sum(occupancy[peak + 1:]) == 0 and occupancy[peak] > 0 and
                (not ordered or command_stalls > 0 and return_stalls > 0), "global reference accounting or schedule coverage differs")
    else:
        require(commands == returns == peak == sum(occupancy) == 0, "isolated lanes used shared model")
    planar = planar_sha256(joined)
    require(planar == previous["standard_planar_i420_sha256"] and digest(joined) == previous["joined_macroblock_order_i420_sha256"],
            "combined eight-lane stock I420 digest differs")
    print(f"{out.name}: barrier {cycles:,}, budget margin {BUDGET - cycles:,}, {commands:,} shared beats, peak {peak}", flush=True)
    return {"lanes": lane_data, "picture_barrier_cycles": cycles, "publication_registration_cycles": publication_delay,
            "budget_margin_cycles": BUDGET - cycles, "accepted_command_beats": commands, "accepted_return_beats": returns,
            "peak_global_outstanding_reads": peak, "cycles_by_outstanding_count": occupancy,
            "average_global_outstanding_reads": sum(i * clocks for i, clocks in enumerate(occupancy)) / cycles,
            "command_closed_cycles": command_stalls, "return_closed_cycles": return_stalls, "response_head_wait_cycles": head_wait,
            "l1_read_macroblocks": sum(row[0] == b"L1_READ" for trace in lane_records for row in trace),
            "intra_macroblocks": sum(row[0] == b"INTRA" for trace in lane_records for row in trace),
            "full_macroblocks": LAST + 1, "positive_terminations": previous["positive_terminations"],
            "standard_planar_i420_sha256": planar, "macroblock_order_i420_sha256": digest(joined),
            "model_log_sha256": digest(log), "resources": (out / "resources.txt").read_text().strip()}


def replay(args, model, ordered, shared, serial, previous, stock, label, *, publication_delay=0, extra_args=()):
    out = args.output / label
    out.mkdir(mode=0o700)
    log = out / "model.log"
    with log.open("xb") as stream:
        run = subprocess.run(["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", out / "resources.txt",
                              model, args.au0, args.au3, *(args.serial / name for name in INPUTS),
                              str(int(ordered)), str(int(shared)), *args.intra, *extra_args],
                             cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=850)
    if run.returncode:
        lines = log.read_bytes().splitlines()
        require(False, lines[-1].decode() if lines else "eight-slice model failed before producing a trace")
    return evaluate(out, ordered, shared, serial, previous, stock, publication_delay)


def inputs(args):
    control, _, donor = verified_inputs(args)
    sealed, prior = (json.loads((HERE / name).read_text()) for name in (SERIAL_RESULT, VCL7_RESULT))
    require(digest(args.serial / SERIAL_RESULT) == digest(HERE / SERIAL_RESULT), "sealed complete serial receipt differs")
    for name, key in zip(INPUTS, ("joined_inter_input_sha256", "joined_colocated_input_sha256"), strict=True):
        require(digest(args.serial / name) == sealed[key], f"sealed complete AU4 {name} changed")
    stock = args.serial / "private-original-stock-macroblocks.i420"
    require(digest(stock) == sealed["stock_macroblock_order_i420_sha256"], "complete stock AU4 raster changed")
    require(all(digest(path) == prior["intra_vector_sha256"][str(mb)] for path, mb in zip(args.intra, INTRAS, strict=True)),
            "one of the three original intra cases changed")
    for label in LABELS:
        require(digest(args.serial / label / "model.log") == sealed["results"][label]["verilator_log_sha256"],
                "complete serial arithmetic trace changed")
        require(digest(args.serial / label / "au4-raster-direct.log") == SERIAL_DIRECT_SHA256,
                "complete serial raster Direct trace changed")
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == sealed["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse worker changed")
    return control, donor, sealed, stock, workers


def parser():
    result = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "sparse_workers", "serial"):
        result.add_argument(name, type=lambda value: Path(value).resolve())
    result.add_argument("intra", type=lambda value: Path(value).resolve(), nargs=3)
    result.add_argument("--verilator", default="verilator")
    return result


def compile_decoder(args, control, donor, sealed, workers, *, bus_file, driver_transform=driver, entry_transform=str,
                    extra=(), options=()):
    entry = args.output / ENTRY
    entry.write_text(entry_transform((HERE / ENTRY).read_text()))
    model, compiled = build(args, control, donor, driver=driver_transform, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION, bus_file, entry, *extra),
                            source_overrides=((ENTROPY, entropy), (MOTION, motion), (MONITOR, monitor),
                                              ("b_intra_predict.inc", lambda source: intra(capture_intra(source)))),
                            verilator_options=options)
    instrumentation = {"au4_vcl_raster.inc", "sony_b_intra_tb.cpp", MONITOR, "b_intra_predict.inc", BUS, ENTRY}
    instrumentation.update(path.name for path in extra)
    require(all(value == sealed["compiled_sources_sha256"][key] for key, value in compiled.items() if key not in instrumentation),
            "live slice replay changed sealed decode datapath RTL")
    return model, compiled


def receipt(compiled):
    return {"schema": "hawkeye-sony-au4-live-eight-slice-shared-reference-v1", "source_au": 4, "physical": False,
            "continuous_clip": False, "lane_count": 8, "comparison_cycles_at_125mhz_32fps": BUDGET,
            "reference_beat_bytes": 32, "prior_serial_receipt_sha256": digest(HERE / SERIAL_RESULT),
            "prior_serial_raster_direct_sha256": SERIAL_DIRECT_SHA256,
            "compiled_sources_sha256": compiled, "results": {}}


def compare_reference_order(actual, control):
    require([row["address_order_signature"] for row in actual["lanes"]] ==
            [row["address_order_signature"] for row in control["lanes"]], "shared DDR changed a lane's accepted reference order")


def main():
    args = parser().parse_args()
    control, donor, sealed, stock, workers = inputs(args)
    args.output.mkdir(mode=0o700)
    model, compiled = compile_decoder(args, control, donor, sealed, workers, bus_file=write_bus(args.output))
    result = receipt(compiled)
    result["scope"] = "Eight live original AU4 decoder instances with host ordered reference-memory service"
    for label, ordered in zip(LABELS, (False, True), strict=True):
        serial, previous = args.serial / label, sealed["results"][label]
        independent = replay(args, model, ordered, False, serial, previous, stock, f"independent-{label}")
        result["results"][f"independent-{label}"] = independent
        (args.output / MAIN_RESULT).write_text(json.dumps(result, indent=2) + "\n")
        shared = replay(args, model, ordered, True, serial, previous, stock, f"shared-{label}")
        compare_reference_order(shared, independent)
        result["results"][f"shared-{label}"] = shared
        (args.output / MAIN_RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
