#!/usr/bin/env python3
"""Join the original mixed-list VCL7 and both intra handoffs after six sealed slices."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from probe_au4_vcl3 import probe
from probe_au4_vcl7_complete import LAST, RESULT as SOURCE, SECOND_INTRA
from probe_au4_vcl7_l1_direct import DIRECT, INTRA, LAST as PRIOR_LAST, RECORDS, START, STOCK
from replay_au4_packed_reference import HERE, MB_TAGS, build, change, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, WIDE_SCHEDULES, sparse_top
from replay_au4_vcl3_sparse import append_vectors
from replay_au4_vcl5_through_next_row import capture_intra
from replay_au4_vcl6_complete import RESULT as VCL6_RESULT, driver as six_driver, raster as six_raster
from replay_au4_vcl7_first_l1 import MOTION
from replay_au4_vcl7_l1_direct import RESULT as DIRECT_RTL, check_direct, direct_motion
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY
from stage_au4_vcl7_l1_direct import entropy, motion


RESULT = "sony-b-au4-vcl7-complete-rtl.json"


def driver(source):
    source = six_driver(source)
    source = change(source, "sixth_vcl_start = 20160, sixth_vcl_end = 24239;",
                    f"sixth_vcl_start = 20160, seventh_vcl_start = {START}, seventh_vcl_end = {LAST};")
    source = change(source, "address == sixth_vcl_start; }", "address == sixth_vcl_start || address == seventh_vcl_start; }")
    source = change(source, "sample.x <= sixth_vcl_end && (sample.direction == 1 || sample.direction == 4",
                    "sample.x <= seventh_vcl_end && (sample.direction == 1 || sample.direction == 2 || sample.direction == 4")
    source = source.replace("sample.direction == 4", "(sample.direction == 4 || sample.direction == 6)")
    if source.count("const unsigned handle = handles[0];") != 2:
        raise ValueError("sealed prediction handle sites changed")
    source = source.replace("const unsigned handle = handles[0];", "const unsigned handle = handles[(sample.direction == 2 || sample.direction == 6) ? 1 : 0];")
    source = change(source, "references[0][address + 4 * word + byte]",
                    "references[handle == handles[1] ? 1 : 0][address + 4 * word + byte]")
    source = change(source, "dut.result_part_mode0 == sample.direction,",
                    "dut.result_part_mode0 == (sample.direction == 6 ? 4 : sample.direction),")
    source = change(source, "dut.slice_l1_handle = handles[1];",
                    "dut.slice_l1_handle = sample.direction == 6 ? handles[1] ^ 0xffff : handles[1];")
    source = change(source, "sample.x + 1 == sixth_vcl_start || sample.x == native_last);",
                    "sample.x + 1 == sixth_vcl_start || sample.x + 1 == seventh_vcl_start || sample.x == native_last);")
    source = change(source, 'count == sixth_vcl_end + 1, "expected six complete original AU4 VCLs"',
                    'count == seventh_vcl_end + 1, "expected seven complete original AU4 VCLs"')
    source = change(source, "check(argc == 12,", "check(argc == 14,")
    source = change(source, "    const auto intra_case = read_intra(argv[11]);",
                    """    const std::array<IntraCase, 3> intras{read_intra(argv[11]), read_intra(argv[12]), read_intra(argv[13])};
    const IntraCase* active_intra = nullptr;""")
    source = change(source, "        if (address == intra_case.address) {",
                    """        if (address == seventh_vcl_start) std::cout << "PACKED_SIXTH_CYCLES " << dut.cycles() << '\\n';
        const auto candidate = std::find_if(intras.begin(), intras.end(), [&](const IntraCase& item) { return item.address == address; });
        if (candidate != intras.end()) {
            const auto& intra_case = *candidate;
            active_intra = &intra_case;""")
    source = change(source, "            if (address == intra_case.address + 1 || address == intra_case.address + 240) {",
                    "            if (active_intra && (address == active_intra->address + 1 || address == active_intra->address + 240)) {")
    return change(source, "            if (address + 1 != second_vcl_start && address + 1 != third_vcl_start && address + 1 != fourth_vcl_start && address + 1 != fifth_vcl_start && address + 1 != sixth_vcl_start && address + 1 < count)",
                  """            if (sample.direction == 2 || sample.direction == 6)
                std::cout << "L1_READ " << address << ' ' << dut.reference_handle() << ' ' << result[0] << ' '
                          << sample.mv_x << ' ' << sample.mv_y << '\\n';
            if (address + 1 != second_vcl_start && address + 1 != third_vcl_start && address + 1 != fourth_vcl_start && address + 1 != fifth_vcl_start && address + 1 != sixth_vcl_start && address + 1 != seventh_vcl_start && address + 1 < count)""")


def raster(source):
    return change(six_raster(source), "rows_y = 1616, rows_c = 808", "rows_y = 1888, rows_c = 944")


def comparable_prefix(lines):
    records = list(lines)
    # MB27815 retires an AU3 read and an intra bottom-edge check together.
    for index, (before, after) in enumerate(zip(records, records[1:])):
        if before.startswith(b"INTRA_READBACK 27815 ") and after.startswith(b"L1_READ 27815 "):
            records[index:index + 2] = [after, before]
            break
    return records


def replay(args, model, schedule, records, expected, stock, intra, previous, standalone, source):
    name, syntax, prediction, reference, ordered = schedule
    out = args.output / name
    out.mkdir(mode=0o700)
    log, capture = out / "model.log", out / "decoded-through-vcl7-macroblocks.i420"
    resources = out / "resources.txt"
    with log.open("xb") as stream:
        result = subprocess.run(["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", resources, model,
                                 args.au0, args.au3, str(syntax), args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                                 str(LAST + 1), capture, str(prediction), str(reference), str(int(ordered)), *intra],
                                cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=1500)
    lines = log.read_bytes().splitlines()
    require(result.returncode == 0, lines[-1].decode() if lines else f"same-instance VCL7 failed with exit {result.returncode}")
    return evaluate(args, out, schedule, records, expected, stock, previous, standalone, source, lines)


def evaluate(args, out, schedule, records, expected, stock, previous, standalone, source, lines):
    name, _, _, _, ordered = schedule
    log, capture = out / "model.log", out / "decoded-through-vcl7-macroblocks.i420"
    old = args.vcl6 / name
    old_log, old_capture = old / log.name, old / "decoded-through-vcl6-macroblocks.i420"
    prior_motion = (old / "au4-raster-direct.log").read_bytes()
    actual_motion = (out / "au4-raster-direct.log").read_bytes()
    require(digest(old_log) == previous["verilator_log_sha256"] and digest(old_capture) == previous["joined_i420_sha256"] and
            lines[:len(prefix := old_log.read_bytes().splitlines()[:-2])] == prefix and actual_motion.startswith(prior_motion),
            "same-instance VCL7 changed an earlier slice transcript")
    seventh_line = len(prefix) + 1
    witness_log = args.vcl7_direct / name / log.name
    witness_prefix = witness_log.read_bytes().splitlines()[:-2]
    require(digest(witness_log) == standalone["verilator_log_sha256"] and
            comparable_prefix(lines[seventh_line:seventh_line + len(witness_prefix)]) == comparable_prefix(witness_prefix),
            "same-instance VCL7 changed the original proven AU3/first-intra prefix")
    require(digest(capture) == digest(stock) and capture.stat().st_size == (LAST + 1) * 384,
            "same-instance seven-slice stock reconstruction differs")
    with capture.open("rb") as stream:
        require(sha256(stream.read(old_capture.stat().st_size)).hexdigest() == previous["joined_i420_sha256"] and
                sha256(stream.read((PRIOR_LAST - START + 1) * 384)).hexdigest() == standalone["stock_matched_i420_sha256"],
                "same-instance capture changed earlier six-slice or mixed-list stock prefix")
    motion_path = out / "vcl7-direct.log"
    motion_path.write_bytes(actual_motion[len(prior_motion):])
    typed_candidates = check_direct(motion_path, expected, records)
    events = {}
    seventh = [fields for line in lines[seventh_line:] if (fields := line.split())]
    for tag in (b"INTRA", b"INTRA_EDGES", b"INTRA_READBACK", b"L1_READ", b"VCL_END", b"VCL_TOTAL", b"PACKED_PEAK_CREDITS"):
        events[tag.decode()] = [list(map(int, fields[1:])) for fields in seventh if fields[0] == tag]
    require([item[:4] for item in events["INTRA"]] == [[INTRA, 384, 14, 75], [SECOND_INTRA, 384, 14, 75]] and
            events["INTRA_EDGES"] == [[INTRA, 64], [SECOND_INTRA, 64]] and
            events["INTRA_READBACK"] == [[INTRA + 1, 32], [INTRA + 240, 32], [SECOND_INTRA + 1, 32], [SECOND_INTRA + 240, 32]],
            "second original VCL7 intra reconstruction or edge publication differs")
    require(events["L1_READ"] == standalone["native_L1_fetches"] and
            events["VCL_END"] == [source["native_positive_termination"]] and
            events["PACKED_PEAK_CREDITS"] == ([[4]] if ordered else [[1]]), "VCL7 reference ownership, credits or positive termination differs")
    boundary, = [int(line.split()[1]) for line in lines if line.startswith(b"PACKED_SIXTH_CYCLES ")]
    (count, total), = events["VCL_TOTAL"]
    require(count == LAST + 1 and boundary == previous["total_cycles"], "same-instance six-slice timing changed")
    inter_outputs = [fields for fields in seventh if fields[0] in MB_TAGS]
    require(len(inter_outputs) == LAST - START - 1, "unexpected number of original VCL7 inter macroblocks")
    print(f"{name}: VCL7 {total - boundary:,} cycles; through seven slices {total:,}", flush=True)
    return {"vcl7_cycles": total - boundary, "total_cycles": total, "vcl7_raster_direct_candidates": typed_candidates,
            "vcl7_aligned_reference_beats": sum(int(row[6]) for row in inter_outputs),
            "joined_i420_sha256": digest(capture), "verilator_log_sha256": digest(log), "checkpoints": events,
            "resources": (out / "resources.txt").read_text().strip()}


def report_base(output, stock, compiled, intra):
    return {"schema": "hawkeye-sony-au4-vcl7-complete-rtl-v1", "physical": False, "source_au": 4, "vcl7_span": [START, LAST],
            "vcl6_receipt_sha256": digest(HERE / VCL6_RESULT), "vcl7_prefix_rtl_receipt_sha256": digest(HERE / DIRECT_RTL),
            "vcl7_source_sha256": digest(HERE / SOURCE), "stock_macroblock_order_i420_bytes": stock.stat().st_size,
            "stock_macroblock_order_i420_sha256": digest(stock), "stock_i420_region_dimensions": [3840, 1888],
            "joined_inter_input_sha256": digest(output / "private-vectors.txt"),
            "joined_colocated_input_sha256": digest(output / "private-colocated.txt"),
            "intra_vector_sha256": {str(mb): digest(path) for mb, path in zip((16327, INTRA, SECOND_INTRA), intra, strict=True)},
            "compiled_sources_sha256": compiled, "build_resources": (output / "rtl-build-resources.txt").read_text().strip(),
            "results": {}}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "fixture", "headers", "sparse_workers", "source_oracle",
                 "vcl5", "vcl6", "vcl7_direct"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    native = json.loads(probe.SOURCE.read_text())
    header = native["pictures"][0]["slices"][6]
    base_path, witness_path, source_path = (HERE / name for name in (VCL6_RESULT, DIRECT_RTL, SOURCE))
    previous, standalone, source = (json.loads(path.read_text()) for path in (base_path, witness_path, source_path))
    records_path, stock = (args.source_oracle / name for name in (RECORDS, STOCK))
    require(digest(args.source_oracle / SOURCE) == digest(source_path) and digest(records_path) == source["private_records_sha256"] and
            digest(stock) == source["joined_stock_macroblock_order_i420_sha256"], "expected sealed complete VCL7 source oracle")
    vcl5_intra = args.vcl5 / "private-intra-16327.txt"
    vcl7_intras = tuple(args.source_oracle / f"private-intra-{mb}.txt" for mb in (INTRA, SECOND_INTRA))
    require(digest(vcl5_intra) == previous["intra_vector_sha256"] and
            all(digest(path) == source["native_intra"][str(mb)]["fixture_sha256"]
                for path, mb in zip(vcl7_intras, (INTRA, SECOND_INTRA), strict=True)), "source intra fixture changed")
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == previous["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse reconstruction changed")
    args.output.mkdir(mode=0o700)
    for name, key in (("private-vectors.txt", "joined_inter_input_sha256"), ("private-colocated.txt", "joined_colocated_input_sha256")):
        path = args.vcl6 / name
        require(digest(path) == previous[key], f"sealed six-slice input changed at {name}")
        shutil.copyfile(path, args.output / name)
    records = json.loads(records_path.read_text())
    expected = append_vectors(args, header, records, args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                              START, LAST, complete_slice=True, omit_intra=True, allow_l1_extended=True, direct_motion=direct_motion)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION),
                            source_overrides=((ENTROPY, entropy), (MOTION, motion), ("b_intra_predict.inc", capture_intra)))
    require(all(value == standalone["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {"au4_vcl_raster.inc", "sony_b_intra_tb.cpp"}), "complete VCL7 changed the sealed mixed-list RTL")
    report = report_base(args.output, stock, compiled, (vcl5_intra, *vcl7_intras))
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        report["results"][name] = replay(args, model, schedule, records, expected, stock, (vcl5_intra, *vcl7_intras),
                                        previous["results"][name], standalone["results"][name], source)
        (args.output / RESULT).write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
