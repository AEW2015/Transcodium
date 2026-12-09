#!/usr/bin/env python3
"""Replay three unchanged Sony AU4 VCLs through one sparse packed reconstruction DUT."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from probe_au4_vcl3 import COLUMNS, DETAIL, HERE, LAST, RESULT as SOURCE_NAME, START, STOCK, probe
from replay_au4_packed_reference import COLOCATED, MB_TAGS, VECTORS, build, change, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, SPARSE_PROOF, WIDE_SCHEDULES, sparse_top, wide_driver
from test_au4_restart import first


BASELINE = HERE / "sony-b-au4-sparse-reconstruction.json"
SOURCE = HERE / SOURCE_NAME
HEADERS_SHA = "ede96fe2e8fff99ff6bd86e1a3b99c4af59777c339e3f86470c6e522661857fe"
RESULT = "sony-b-au4-vcl3-sparse-reconstruction.json"


def driver(source):
    source = wide_driver(source)
    source = change(source, "constexpr unsigned second_vcl_end = 7919;",
                    "constexpr unsigned third_vcl_start = 7920;\nconstexpr unsigned third_vcl_end = 11999;")
    source = change(source, "address == 0 || address == second_vcl_start;", "address == 0 || address == second_vcl_start || address == third_vcl_start;")
    source = change(source, "sample.x <= second_vcl_end", "sample.x <= third_vcl_end")
    source = change(source, "sample.x + 1 == second_vcl_start || sample.x == native_last",
                    "sample.x + 1 == second_vcl_start || sample.x + 1 == third_vcl_start || sample.x == native_last")
    source = change(source, 'count == second_vcl_end + 1, "expected both complete original VCLs"',
                    'count == third_vcl_end + 1, "expected three complete original VCLs"')
    source = change(source, "        unsigned record, active, intra, long_term, whole, ref0;",
                    "        if (address == third_vcl_start) std::cout << \"PACKED_SECOND_CYCLES \" << dut.cycles() << '\\n';\n"
                    "        unsigned record, active, intra, long_term, whole, ref0;")
    return change(source, "address + 1 != second_vcl_start && address + 1 < count",
                  "address + 1 != second_vcl_start && address + 1 != third_vcl_start && address + 1 < count")


def raster(text):
    text = change(text, "owned by the first two original AU4 VCLs.", "owned by the first three original AU4 VCLs.")
    return change(text, "rows_y = 528, rows_c = 264", "rows_y = 800, rows_c = 400")


def fixture(args, header):
    vectors = args.output / "private-au4-vcl1-vcl2-vcl3-vectors.txt"
    colocated = args.output / "private-au3-colocated-vcl1-vcl2-vcl3.txt"
    for name, path in ((VECTORS, vectors), (COLOCATED, colocated)):
        shutil.copyfile(args.archive / name, path)
    records = json.loads((args.vcl3_oracle / DETAIL).read_text())
    expected = append_vectors(args, header, records, vectors, colocated, START, LAST, complete_slice=True)
    return vectors, colocated, expected


def l0_grid_motion(item):
    require(item["SLICE_SUB"] == [[part, 1, 0, 1, 0] for part in range(4)], "expected four whole L0 8x8 subpartitions")
    motion = []
    for part, (list_id, cell, _, _, x, y, dx, dy) in enumerate(sorted(item["MVD"], key=lambda value: value[1])):
        require(list_id == 0 and cell == 4 * part and
                all(entry[0] == 0 and entry[4:] == [x + dx, y + dy] for entry in item["NEXT_GRID"][cell:cell + 4]),
                "four-way L0 MVD does not match the original motion grid")
        motion.append((dx, dy, x + dx, y + dy))
    require(len(motion) == 4, "expected four coded L0 MVDs")
    return motion


def append_vectors(args, header, records, vectors, colocated, start, last, *, complete_slice, l0_grid=False, omit_intra=False,
                   allow_l1_16x16=False, allow_l1_extended=False, direct_motion=None):
    manifest_path = args.fixture / "packet_manifest.json"
    require(digest(manifest_path) == json.loads(probe.SOURCE.read_text())["packet_manifest_sha256"] and
            digest(args.headers) == HEADERS_SHA, "original packet order or scaling lists changed")
    rbsp = first.BASE.row.original_nal(args.fixture, json.loads(manifest_path.read_text()), {"au": first.PICTURE, "first_mb": start})
    payload = rbsp[header["cabac_rbsp_byte_offset"]:]
    require(len(payload) == header["cabac_payload_bytes"] and sha256(payload).hexdigest() == header["cabac_payload_sha256"],
            f"original VCL payload changed at MB{start}")
    _, _, weights, offsets = first.BASE.trace_sources(args.headers)
    entries = sorted((pos, val) for index, _, pos, val in first.BASE.expected_from_trace(args.headers)[2][2] if index == 3)
    require([pos for pos, _ in entries] == list(range(16)), "missing original inter4 scaling list")
    matrices = (weights[2][7], bytes(value for _, value in entries), weights[2][4], weights[2][5])
    expected = []
    with vectors.open("a") as output, colocated.open("a") as colocated_output:
        for address in range(start, last + 1):
            item = records[str(address)]
            mb, = item["NEXT_MB"]
            if mb[2]:
                require(omit_intra and start < address < last, f"unsupported intra entry at MB{address}")
                continue
            skipped, direct = map(bool, mb[:2])
            _, horizontal, vertical, grid = map(bool, mb[3:7])
            l1 = item["NEXT_GRID"][0][0] == 1
            require(not l1 or (allow_l1_extended and not grid) or
                    (allow_l1_16x16 and not (direct or skipped or horizontal or vertical or grid)),
                    f"unsupported L1 mode at MB{address}")
            require((not grid or l0_grid) and not (direct and (horizontal or vertical or grid)),
                    f"unsupported original topology at MB{address}")
            first.colocated_vector(colocated_output, address, direct, item)
            if direct:
                motion, neighbors, fallback = (direct_motion or first.original_direct)(item)
                require(all(tuple(cell[4:]) == motion[0][2:] for cell in item["NEXT_GRID"]),
                        f"spatial Direct differs from native motion at MB{address}")
            elif l1:
                motion = []
                positions = (0, 8) if horizontal else (0, 4) if vertical else (0,)
                for actual, start_cell in zip(sorted(item["MVD"], key=lambda value: value[1]), positions, strict=True):
                    list_id, cell, _, _, x, y, dx, dy = actual
                    require(list_id == 1 and cell == start_cell, f"native coded L1 motion family differs at MB{address}")
                    motion.append((dx, dy, x + dx, y + dy))
                require(len(item["NEXT_GRID"]) == 16, f"missing coded L1 grid at MB{address}")
                for index, row in enumerate(item["NEXT_GRID"]):
                    partition = index >> 3 if horizontal else (index >> 2) & 1 if vertical else 0
                    require(row == [1, index, 0, 65539, *motion[partition][2:]], f"native AU3 ownership or motion differs at MB{address}")
                neighbors, fallback = None, False
            else:
                motion = l0_grid_motion(item) if grid else first.motion_records(item, None, False, horizontal, vertical)
                neighbors, fallback = None, False
            kind = 0 if direct else 22 if grid else 4 + 2 * l1 if horizontal else 5 + 2 * l1 if vertical else 1 + int(l1)
            direction = (6 if l1 else 4) if direct else 5 if grid else 2 if l1 else 1
            type_contexts = 1 if skipped else 2 if direct else 7 if horizontal or vertical or grid else 4
            cbp, tx, qp, delta = mb[7:11]
            steps = {phase: values for phase, *values in item["CABAC"]}
            left = records[str(address - 1)]["NEXT_MB"][0] if address % COLUMNS else None
            above = records[str(address - COLUMNS)]["NEXT_MB"][0] if address >= start + COLUMNS else None
            neighbors_in_slice = [edge for edge in (left, above) if edge]
            left_chroma, above_chroma = (edge[7] >> 4 if edge else 0 for edge in (left, above))
            cbp_context = (81 + (left_chroma == 2) + 2 * (above_chroma == 2) if cbp >> 4
                           else 77 + (left_chroma != 0) + 2 * (above_chroma != 0))
            require(steps["skip"][4] == 24 + sum(not edge[0] for edge in neighbors_in_slice) and
                    steps["terminate"][3] == (complete_slice and address == last), f"original B-skip or terminate differs at MB{address}")
            pred, recon = ("".join(value for _, value in sorted(item[name])) for name in ("PRED", "RECON"))
            updates = item.get("MVD_CONTEXT", [])
            print(first.PICTURE, 6, header["slice_qp_y"], header["initial_cabac_offset"], kind, direction,
                  *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3], *motion[0][2:],
                  payload[:8].hex(), pred, len(updates), file=output)
            for update in updates:
                print(*update, file=output)
            print(len(payload) - 8 if address == start else 0, cbp, tx, qp, delta, *offsets[2], file=output)
            for phase in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(phase, steps.get("cbp", steps["skip"]))[:3], file=output)
            if address == start:
                print(payload[8:].hex(), file=output)
            print(*(matrix.hex() for matrix in matrices), recon, file=output)
            level_index = first.PICTURE - 3
            levels = {(level_index, category, block, position): level for category, block, position, level in item.get("LEVEL", [])}
            references = first.THIRD.prior.luma4_references if not tx and cbp & 15 else first.BASE.block_references
            for block in references(levels, level_index, cbp):
                print(*block, file=output)
            motion += [(0, 0, 0, 0)] * (4 - len(motion))
            print(address, *motion[0][:2], *steps["skip"], cbp_context, type_contexts, 1, 1, 1, 1, 0, int(horizontal),
                  *motion[1], int(vertical), int(grid), sum(edge[8] for edge in neighbors_in_slice), *motion[2], *motion[3], file=output)
            expected.append({"address": address, "direct": direct, "neighbors": neighbors, "diagonal_fallback": fallback})
    return expected


def replay(args, model, inputs, schedule, previous, source, header):
    name, syntax, prediction, reference, ordered = schedule
    vectors, colocated, expected = inputs
    out = args.output / name
    out.mkdir(mode=0o700)
    log = out / "model.log"
    capture = out / "decoded-au4-first-three-vcls.i420"
    resources = out / "resources.txt"
    with log.open("xb") as stream:
        result = subprocess.run(["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", resources, model, args.au0, args.au3,
                                 str(syntax), vectors, colocated, str(LAST + 1), capture, str(prediction), str(reference),
                                 str(int(ordered))], cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=1500)
    timeline = log.read_bytes().splitlines()
    require(result.returncode == 0, timeline[-1].decode() if timeline else f"model failed with status {result.returncode}")
    prior_log = args.sparse_baseline / name / log.name
    prior_motion = prior_log.parent / "au4-raster-direct.log"
    motion = out / prior_motion.name
    require(digest(prior_log) == previous["verilator_log_sha256"] and digest(prior_motion) == previous["raster_candidate_log_sha256"],
            "sealed two-VCL schedule artifacts changed")
    prior_trace = prior_log.read_bytes().splitlines()[:-2]
    require(timeline[:len(prior_trace)] == prior_trace, "VCL3 extension changed the sealed VCL1 or VCL2 timeline")
    expected_motion = prior_motion.read_bytes()
    actual_motion = motion.read_bytes()
    require(actual_motion.startswith(expected_motion), "VCL3 extension changed the sealed VCL1 or VCL2 Direct candidates")
    third_motion = out / "vcl3-direct.log"
    third_motion.write_bytes(actual_motion[len(expected_motion):])
    direct_count = first.check_neighbors(third_motion, expected[COLUMNS:])
    require(digest(capture) == source["stock_joined_i420_sha256"], "joined three-VCL I420 differs from independent stock reconstruction")
    third_start = [list(map(int, line.split()[1:])) for line in timeline if line.startswith(b"VCL_START 7920 ")]
    third_end = [list(map(int, line.split()[1:])) for line in timeline if line.startswith(b"VCL_END 11999 ")]
    require(third_start == [[START, 0, 0, 9, 510, header["initial_cabac_offset"]]] and
            third_end == [[*source["native_positive_terminate"], source["native_cabac_payload_bytes"]]],
            "third VCL restart or native positive termination differs")
    inter4 = [list(map(int, line.split()[1:])) for line in timeline if line.startswith(b"INTER4 ")]
    require([item[0] for item in inter4] == source["coded_luma4_mb_addresses"] and
            all(item[1] == 26 for item in inter4), "native coded inter4 addresses or slot coverage differs")
    _, count, total = timeline[-1].decode().split()
    first_end, = [int(line.split()[1]) for line in timeline if line.startswith(b"PACKED_FIRST_CYCLES ")]
    second_end, = [int(line.split()[1]) for line in timeline if line.startswith(b"PACKED_SECOND_CYCLES ")]
    peak, = [int(line.split()[1]) for line in timeline if line.startswith(b"PACKED_PEAK_CREDITS ")]
    requests = [int(fields[6]) for line in timeline if (fields := line.split())[0] in MB_TAGS]
    require(int(count) == len(requests) == LAST + 1 and first_end == previous["first_vcl_cycles"] and
            second_end == previous["combined_cycles"] and 1 <= peak <= 4 and (not ordered or peak == 4),
            "new schedule changed old cycles or lost reference coverage")
    print(f"{name}: VCL3 {int(total) - second_end:,} cycles, all three {int(total):,}", flush=True)
    return {"syntax_gap_cycles": syntax, "ordered_refills": ordered, "vcl_cycles": [first_end, second_end - first_end, int(total) - second_end],
            "combined_cycles": int(total), "aligned_32_byte_reference_beats": [sum(requests[:3840]), sum(requests[3840:START]), sum(requests[START:])],
            "peak_reference_credits": peak, "vcl3_raster_direct_candidates": direct_count, "vcl3_inter4_cabac_slot_records": inter4,
            "vcl3_restart": third_start[0], "vcl3_termination": third_end[0], "combined_i420_sha256": digest(capture),
            "combined_direct_log_sha256": digest(motion), "vcl3_direct_log_sha256": digest(third_motion),
            "verilator_log_sha256": digest(log), "resources": resources.read_text().strip()}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "vcl3_oracle", "fixture", "headers",
                 "sparse_baseline", "sparse_workers"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    source, baseline = (json.loads(path.read_text()) for path in (SOURCE, BASELINE))
    native = json.loads(probe.SOURCE.read_text())
    header = native["pictures"][0]["slices"][2]
    require(digest(args.vcl3_oracle / SOURCE_NAME) == digest(SOURCE) and
            digest(args.vcl3_oracle / DETAIL) == source["original_source_trace_details_sha256"] and
            digest(args.vcl3_oracle / STOCK) == source["stock_joined_i420_sha256"] and
            source["native_audit_sha256"] == digest(probe.SOURCE), "sealed VCL3 source artifacts changed")
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    expected_hashes = json.loads(SPARSE_PROOF.read_text())["compiled_sources_sha256"]
    require(all(digest(worker) == expected_hashes[worker.name] == baseline["compiled_sources_sha256"][worker.name]
                for worker in workers), "sparse workers differ from proven sources")
    args.output.mkdir(mode=0o700)
    inputs = fixture(args, header)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster, extra_sources=workers)
    require(all(value == baseline["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {"au4_vcl_raster.inc", "sony_b_intra_tb.cpp"}), "VCL3 extension changed an existing RTL source")
    receipt = {"schema": "hawkeye-sony-au4-third-vcl-sparse-rtl-v1", "physical": False, "original_au": 4,
               "vcl_macroblock_spans": [[0, 3839], [3840, 7919], [START, LAST]], "stock_i420_dimensions": [3840, 800],
               "stock_i420_bytes": source["stock_joined_i420_bytes"], "source_sha256": digest(SOURCE),
               "prior_sparse_rtl_sha256": digest(BASELINE), "original_cabac_payload_sha256": header["cabac_payload_sha256"],
               "input_vectors_sha256": digest(inputs[0]), "colocated_vectors_sha256": digest(inputs[1]),
               "reference_rasters_sha256": control["reference_rasters_sha256"], "compiled_sources_sha256": compiled,
               "build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(), "results": {}}
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        receipt["results"][name] = replay(args, model, inputs, schedule, baseline["results"][name], source, header)
        (args.output / RESULT).write_text(json.dumps(receipt, indent=2) + "\n")
    first_result, second_result = receipt["results"].values()
    require(first_result["combined_direct_log_sha256"] == second_result["combined_direct_log_sha256"] and
            first_result["vcl3_inter4_cabac_slot_records"] == second_result["vcl3_inter4_cabac_slot_records"],
            "reference stall schedule changed Direct or native inter4 checkpoints")


if __name__ == "__main__":
    main()
