#!/usr/bin/env python3
"""Compare original four-slice AU4 lanes and one shared ordered DDR simulation."""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from replay_au4_packed_reference import HERE, MB_TAGS, build, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, sparse_top
from replay_au4_vcl3_sparse import RESULT as VCL3_NAME
from replay_au4_vcl4_complete import RESULT as VCL4_NAME
from replay_au4_vcl5_through_next_row import INPUTS
from stage_au4_shared_ddr import MONITOR, driver, monitor, raster
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY, entropy


BUS = "au4_shared_ddr_bus.inc"
BOUNDS = (0, 3840, 7920, 12000, 16080)
BUDGET = 3_906_250
RESULT = "sony-b-au4-vcl1-vcl4-shared-ddr-model.json"


def baseline(prior_log):
    macroblocks, arithmetic = [], []
    for line in prior_log.read_bytes().splitlines():
        fields = line.split()
        if fields[0] in MB_TAGS:
            macroblocks.append(fields[1:9])
        elif fields[0] in {b"VCL_START", b"VCL_END", b"L0_GRID", b"INTER4"}:
            arithmetic.append(fields)
        elif fields[0] in {b"MB0_END", b"DIRECT_END", b"FIRST_ROW_END"}:
            arithmetic.append([b"MB_END", *fields[1:]])
    require(len(macroblocks) == BOUNDS[-1], "sealed scalar syntax transcript is incomplete")
    return macroblocks, arithmetic


def replay(args, model, name, ordered, shared, previous, earlier, reference, *, publication_delay=0):
    out = args.output / name
    out.mkdir(mode=0o700)
    log = out / "model.log"
    with log.open("xb") as stream:
        run = subprocess.run([model, args.au0, args.au3, args.vcl4 / "private-vectors.txt",
                              args.vcl4 / "private-colocated.txt", str(int(ordered)), str(int(shared))],
                             cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=1200)
    lines = log.read_bytes().splitlines()
    require(run.returncode == 0, lines[-1].decode() if lines else "four-slice model failed without a transcript")
    return evaluate(out, name, ordered, shared, previous, earlier, reference, lines, publication_delay=publication_delay)


def evaluate(out, name, ordered, shared, previous, earlier, reference, lines, *, publication_delay=0):
    log = out / "model.log"
    lane_lines = defaultdict(list)
    memory = {}
    for line in lines:
        tag, *fields = line.split()
        if tag == b"LANE":
            lane_lines[int(fields[0])].append(fields[1:])
        elif tag == b"LANE_MEMORY":
            memory[int(fields[0])] = list(map(int, fields[1:]))
    barrier, = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"BARRIER ")]
    occupancy, = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"OCCUPANCY ")]
    cycles, commands, returns, max_pending, command_stalls, return_stalls, head_wait = barrier
    expected_counts = [*earlier["aligned_32_byte_reference_beats"], previous["vcl4_aligned_32_byte_reference_beats"]]
    expected_cycles = [*earlier["vcl_cycles"], previous["vcl4_cycles"]]
    wanted_mb, wanted_arithmetic = reference
    observed_arithmetic = []
    captures = sha256()
    lanes = []
    for index, (first, end) in enumerate(zip(BOUNDS[:-1], BOUNDS[1:], strict=True)):
        lane = lane_lines[index]
        mb = [fields for fields in lane if fields[0] == b"MB"]
        require([int(fields[1]) for fields in mb] == list(range(first, end)) and
                [fields[2:10] for fields in mb] == wanted_mb[first:end], f"slice {index + 1} reference/syntax transcript differs")
        observed_arithmetic.extend(fields for fields in lane if fields[0] in {b"VCL_START", b"VCL_END", b"L0_GRID", b"INTER4", b"MB_END"})
        region = (out / f"slice{index + 1}.i420").read_bytes()
        require(len(region) == (end - first) * 384, f"slice {index + 1} capture length differs")
        captures.update(region)
        total, = [list(map(int, fields[1:])) for fields in lane if fields[0] == b"SLICE_TOTAL"]
        first_mb, last_mb, lane_cycles, reads, lane_peak = total
        finished, address_signature, issued, returned, credit_peak, blocked = memory[index]
        require((first_mb, last_mb, reads) == (first, end - 1, expected_counts[index]) and finished == lane_cycles,
                f"slice {index + 1} lifecycle or reference service differs")
        if shared:
            require(issued == returned == reads and lane_peak == credit_peak and 1 <= credit_peak <= 4,
                    f"slice {index + 1} lost a tagged response")
        else:
            # A lane creates its own reset cycle; this existed only on VCL1 in
            # the prior same-instance serial model.
            require(lane_cycles == expected_cycles[index] + bool(index) and issued == returned == 0,
                    f"slice {index + 1} independent timing differs from the sealed serial run ({lane_cycles})")
        lanes.append({"vcl": index + 1, "cycles": lane_cycles, "aligned_32_byte_reference_beats": reads,
                      "address_order_signature": address_signature, "lane_peak_outstanding_reads": lane_peak,
                      "cycles_with_offer_not_granted": blocked, "captured_i420_sha256": sha256(region).hexdigest()})
    require(observed_arithmetic == wanted_arithmetic and captures.hexdigest() == previous["decoded_i420_sha256"],
            "original CABAC arithmetic, slice termination or joined I420 differs")
    direct = (out / "au4-raster-direct.log").read_bytes().splitlines()
    require(sorted(direct) == previous["sorted_direct_records"], "parallel lane spatial Direct candidates differ")
    worst_lane = max(data["cycles"] for data in lanes)
    require(cycles == worst_lane + publication_delay, "four-slice publication barrier differs from final retired RTL cycle")
    if shared:
        require(commands == returns == sum(expected_counts) and sum(occupancy) == cycles and
                sum(occupancy[max_pending + 1:]) == 0 and occupancy[max_pending] > 0 and
                (not ordered or command_stalls > 0 and return_stalls > 0), "shared DDR coverage or accounting differs")
    else:
        require(commands == returns == max_pending == sum(occupancy) == 0, "isolated replay unexpectedly used the shared BFM")
    print(f"{name}: {[lane['cycles'] for lane in lanes]}, barrier {cycles:,}, max pending {max_pending}", flush=True)
    return {"lanes": lanes, "four_slice_barrier_cycles": cycles, "budget_margin_cycles": BUDGET - cycles,
            "command_beats": commands, "return_beats": returns, "peak_global_outstanding_reads": max_pending,
            "cycles_by_global_outstanding_count": occupancy, "cycles_with_offers_on_closed_command_port": command_stalls,
            "cycles_with_due_response_on_closed_return_port": return_stalls, "cycles_due_head_waited_for_destination": head_wait,
            "joined_i420_sha256": captures.hexdigest(), "model_log_sha256": digest(log)}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "sparse_workers", "vcl4"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    earlier_path, previous_path = HERE / VCL3_NAME, HERE / VCL4_NAME
    earlier, previous = (json.loads(path.read_text()) for path in (earlier_path, previous_path))
    for name, expected in INPUTS.items():
        require(digest(args.vcl4 / name) == expected, f"sealed AU4 source changed at {name}")
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == previous["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse reconstruction changed")
    args.output.mkdir(mode=0o700)
    include = args.output / BUS
    shutil.copyfile(HERE / BUS, include)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION, include),
                            source_overrides=((ENTROPY, entropy), (MONITOR, monitor)))
    require(all(value == previous["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {"au4_vcl_raster.inc", "sony_b_intra_tb.cpp", MONITOR, BUS}),
            "shared BFM changed the previous decode RTL")
    receipt = {"scope": "Four original AU4 slices with exact live RTL and shared ordered reference-memory BFM",
               "source_au": 4, "original_vcl_spans": [list(span) for span in zip(BOUNDS[:-1], BOUNDS[1:], strict=True)],
               "span_end_is_exclusive": True, "reference_beat_bytes": 32, "max_per_lane_outstanding": 4,
               "max_global_outstanding": 16, "comparison_cycles_at_125mhz_32fps": BUDGET,
               "previous_vcl3_sha256": digest(earlier_path), "previous_vcl4_sha256": digest(previous_path),
               "inputs_sha256": INPUTS, "compiled_sources_sha256": compiled, "results": {}}
    for label, ordered in (("zero-gaps", False), ("ordered-refills-with-syntax-stalls", True)):
        prior = previous["results"][label].copy()
        prior_folder = args.vcl4 / label
        prior_log = prior_folder / "model.log"
        require(digest(prior_log) == prior["verilator_log_sha256"], "sealed earlier Verilator trace changed")
        direct = (prior_folder / "au4-raster-direct.log").read_bytes()
        partition = direct.splitlines(keepends=True)
        earlier_motion = b"".join(line for line in partition if int(line.split()[0]) < BOUNDS[3])
        fourth_motion = b"".join(line for line in partition if int(line.split()[0]) >= BOUNDS[3])
        require(sha256(earlier_motion).hexdigest() == earlier["results"][label]["combined_direct_log_sha256"] and
                sha256(fourth_motion).hexdigest() == prior["vcl4_direct_log_sha256"], "sealed spatial Direct records changed")
        prior["sorted_direct_records"] = sorted(direct.splitlines())
        trace = baseline(prior_log)
        control = replay(args, model, f"independent-{label}", ordered, False, prior, earlier["results"][label], trace)
        receipt["results"][f"independent-{label}"] = control
        (args.output / RESULT).write_text(json.dumps(receipt, indent=2) + "\n")
        result = replay(args, model, f"shared-{label}", ordered, True, prior, earlier["results"][label], trace)
        require([row["address_order_signature"] for row in result["lanes"]] ==
                [row["address_order_signature"] for row in control["lanes"]], "shared service changed any lane's reference address order")
        receipt["results"][f"shared-{label}"] = result
        (args.output / RESULT).write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
