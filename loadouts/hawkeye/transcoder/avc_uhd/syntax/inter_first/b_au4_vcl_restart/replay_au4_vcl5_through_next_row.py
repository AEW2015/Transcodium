#!/usr/bin/env python3
"""Join four complete Sony AU4 VCLs and the VCL5 prefix through intra bottom-edge reuse."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from probe_au4_vcl3 import EXTENSION, probe
from replay_au4_packed_reference import HERE, MB_TAGS, build, change, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, WIDE_SCHEDULES, sparse_top
from replay_au4_vcl3_sparse import append_vectors, first
from replay_au4_vcl4_complete import RESULT as VCL4_RESULT, driver as four_driver, raster as four_raster
from replay_au4_vcl5_first_intra import MB, START, RESULT as WITNESS_RESULT, checked_source, witness_entropy
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY


LAST = MB + 240
RESULT = "sony-b-au4-vcl5-next-row-rtl.json"
INPUTS = {"private-vectors.txt": "6c26040cc6551a223f6914bd7782e0f321a2645f769bdcc2cf875109b320e713",
          "private-colocated.txt": "2bc3619a7dafa13d3e3551ffcdc92626abfbf4f4a1f95e395195bc521ff50d74"}


def driver(source):
    source = four_driver(source)
    source = change(source, "constexpr unsigned fourth_vcl_end = 16079;",
                    f"constexpr unsigned fifth_vcl_start = {START}, fifth_prefix_end = {LAST};")
    source = change(source, "address == fourth_vcl_start; }", "address == fourth_vcl_start || address == fifth_vcl_start; }")
    source = change(source, "sample.x <= fourth_vcl_end", "sample.x <= fifth_prefix_end")
    source = change(source, "sample.x + 1 == fourth_vcl_start || sample.x == native_last);",
                    "sample.x + 1 == fourth_vcl_start || sample.x + 1 == fifth_vcl_start);")
    source = change(source, 'count == fourth_vcl_end + 1, "expected four complete original AU4 VCLs"',
                    'count == fifth_prefix_end + 1, "expected four complete slices and the original intra next-row check"')
    source = change(source, "check(argc == 11,", "check(argc == 12,")
    source = change(source, "    Predictor dut(count - 1, true);",
                    "    Predictor dut(count - 1, true);\n    const auto intra_case = read_intra(argv[11]);")
    source = change(source, "        unsigned record, active, intra, long_term, whole, ref0;",
                    """        if (address == fifth_vcl_start) std::cout << "PACKED_FOURTH_CYCLES " << dut.cycles() << '\\n';
        if (address == intra_case.address) {
            dut.report_prefix("INTER_PREFIX", address);
            dut.load_intra_weights(intra_case);
            dut.finish_intra(intra_case, gap);
            dut.verify_committed_edges(intra_case);
            dut.report_prefix("INTRA_PREFIX", address + 1);
            continue;
        }
        const auto published = dut.intra_publication_matches();
        unsigned record, active, intra, long_term, whole, ref0;""")
    source = change(source, "            if (address + 1 != second_vcl_start",
                    """            if (address == intra_case.address + 1 || address == intra_case.address + 240) {
                const auto samples = dut.intra_publication_matches() - published;
                check(samples == 32, "original inter successor did not recover the intra edge");
                std::cout << "INTRA_READBACK " << address << ' ' << samples << '\\n';
            }
            if (address + 1 != second_vcl_start""")
    return change(source, "address + 1 != fourth_vcl_start && address + 1 < count)",
                  "address + 1 != fourth_vcl_start && address + 1 != fifth_vcl_start)")


def raster(source):
    return change(four_raster(source), "rows_y = 1072, rows_c = 536", "rows_y = 1120, rows_c = 560")


def capture_intra(source):
    marker = "                        const auto actual = uint8_t(dut.intra_pixels[i/4] >> (8*(i%4)));"
    return change(source, marker, marker + """
                        const unsigned plane = outputs < 4 ? 0 : outputs - 3;
                        const unsigned x = i % 8 + (plane ? 0 : 8 * (outputs % 2));
                        const unsigned y = i / 8 + (plane ? 0 : 8 * (outputs / 2));
                        raster.put(test.address, plane, x, y, actual);""")


def run(args, model, schedule, intra, previous, stock, expected, records):
    name, syntax, prediction, reference, ordered = schedule
    out = args.output / name
    out.mkdir(mode=0o700)
    log, capture = out / "model.log", out / "decoded-through-mb16567-macroblocks.i420"
    resources = out / "resources.txt"
    with log.open("xb") as stream:
        result = subprocess.run(["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", resources, model,
                                 args.au0, args.au3, str(syntax), args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                                 str(LAST + 1), capture, str(prediction), str(reference), str(int(ordered)), intra],
                                cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=1500)
    lines = log.read_bytes().splitlines()
    require(result.returncode == 0, lines[-1].decode() if lines else f"joined model failed with status {result.returncode}")
    older = args.vcl4 / name
    sealed_log = older / log.name
    sealed_capture = older / "decoded-through-vcl4-macroblocks.i420"
    prior_motion = (older / "au4-raster-direct.log").read_bytes()
    actual_motion = (out / "au4-raster-direct.log").read_bytes()
    require(digest(sealed_log) == previous["verilator_log_sha256"] and digest(sealed_capture) == previous["decoded_i420_sha256"] and
            lines[:len(prefix := sealed_log.read_bytes().splitlines()[:-2])] == prefix and actual_motion.startswith(prior_motion),
            "VCL5 extension changed an earlier slice trace, cycle count, or Direct record")
    with capture.open("rb") as stream:
        require(sha256(stream.read(sealed_capture.stat().st_size)).hexdigest() == previous["decoded_i420_sha256"],
                "VCL5 extension changed the sealed VCL1–4 decoded content")
    extra_motion = out / "vcl5-direct.log"
    extra_motion.write_bytes(actual_motion[len(prior_motion):])
    direct = first.check_neighbors(extra_motion, expected[240:])
    require(digest(capture) == digest(stock) and capture.stat().st_size == (LAST + 1) * 384,
            "joined macroblock-ordered I420 capture differs from independent stock")
    tagged = {}
    for label in ("PACKED_FOURTH_CYCLES", "INTER_PREFIX", "INTRA", "INTRA_EDGES", "INTRA_PREFIX",
                  "PACKED_PEAK_CREDITS", "VCL_TOTAL"):
        values, = [list(map(int, line.split()[1:])) for line in lines if line.startswith(label.encode() + b" ")]
        tagged[label] = values
    start, = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"VCL_START 16080 ")]
    readbacks = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"INTRA_READBACK ")]
    require(start == [START, 0, 0, 9, 510, 477] and tagged["INTRA"][:4] == [MB, 384, 14, 75] and
            tagged["INTRA_EDGES"] == [MB, 64] and readbacks == [[MB + 1, 32], [LAST, 32]] and
            tagged["PACKED_FOURTH_CYCLES"] == [previous["total_cycles"]], "VCL5 restart or intra edge readbacks differ")
    for label, address in (("INTER_PREFIX", MB - 1), ("INTRA_PREFIX", MB), ("FIRST_ROW_END", LAST)):
        values = (tagged[label] if label in tagged else
                  next(list(map(int, line.split()[1:])) for line in lines if line.startswith(f"{label} {address + 1} ".encode())))
        state = {phase: data for phase, *data in records[str(address)]["CABAC"]}["terminate"]
        require(values[:5] == [address + 1, *state], f"VCL5 arithmetic checkpoint differs after MB{address}")
        tagged[f"mb_{address}_next_cabac"] = values
    count, total = tagged["VCL_TOTAL"]
    peak, = tagged["PACKED_PEAK_CREDITS"]
    reads = [int(fields[6]) for line in lines[len(prefix):] if (fields := line.split())[0] in MB_TAGS]
    require(count == LAST + 1 and len(reads) == LAST - START and peak == (4 if ordered else 1),
            "VCL5 coverage or credit peak differs")
    cycles = total - previous["total_cycles"]
    print(f"{name}: same-instance through MB{LAST:,}, VCL5 prefix {cycles:,} cycles", flush=True)
    return {"vcl5_prefix_cycles": cycles, "joined_cycles": total, "vcl5_raster_direct_candidates": direct,
            "vcl5_aligned_reference_beats": sum(reads), "vcl5_restart": start, "intra_readbacks": readbacks,
            "checkpoints": tagged, "joined_i420_sha256": digest(capture), "verilator_log_sha256": digest(log),
            "resources": resources.read_text().strip()}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "reference", "fixture", "headers", "sparse_workers", "vcl4"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    prior_path, witness_path = HERE / VCL4_RESULT, HERE / WITNESS_RESULT
    prior, witness, native = (json.loads(path.read_text()) for path in (prior_path, witness_path, probe.SOURCE))
    header = native["pictures"][0]["slices"][4]
    checkpoint = json.loads(EXTENSION.read_text())["pictures"][0]["checkpoints"]["first_intra_8x8"]
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == prior["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse workers changed")
    args.output.mkdir(mode=0o700)
    stock = args.output / "private-original-stock-macroblocks.i420"
    records, (intra, metadata), taps = checked_source(args, native, checkpoint, last=LAST, stock_capture=stock)
    require(digest(intra) == witness["intra_vector_sha256"] and metadata == witness["intra"], "sealed standalone intra fixture changed")
    with stock.open("rb") as stream:
        require(sha256(stream.read(prior["stock_macroblock_order_i420_bytes"])).hexdigest() == prior["stock_macroblock_order_i420_sha256"],
                "stock reconstruction changed before VCL5")
    for name, expected in INPUTS.items():
        path = args.vcl4 / name
        require(digest(path) == expected, f"sealed complete four-slice input changed at {name}")
        shutil.copyfile(path, args.output / name)
    expected = append_vectors(args, header, records, args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                              START, LAST, complete_slice=False, l0_grid=True, omit_intra=True)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION),
                            source_overrides=((ENTROPY, witness_entropy), ("b_intra_predict.inc", capture_intra)))
    require(all(value == witness["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {"b_intra_predict.inc", "au4_vcl_raster.inc", "sony_b_intra_tb.cpp"}),
            "same-instance witness changed an RTL source from the sealed standalone deck")
    report = {"schema": "hawkeye-sony-au4-vcl5-next-row-rtl-v1", "physical": False, "source_au": 4,
              "prior_complete_vcl4_rtl_sha256": digest(prior_path), "prior_vcl5_standalone_rtl_sha256": digest(witness_path),
              "vcl5_native_span": [START, LAST], "vcl5_cabac_payload_sha256": header["cabac_payload_sha256"],
              "stock_macroblock_order_i420_bytes": stock.stat().st_size, "stock_macroblock_order_i420_sha256": digest(stock),
              "vcl5_source_trace_details_sha256": sha256(json.dumps(records, separators=(",", ":")).encode()).hexdigest(),
              "vcl5_ffmpeg_source_taps_sha256": taps, "compiled_sources_sha256": compiled,
              "intra_vector_sha256": digest(intra), "joined_inter_input_sha256": digest(args.output / "private-vectors.txt"),
              "joined_colocated_input_sha256": digest(args.output / "private-colocated.txt"),
              "build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(), "results": {}}
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        report["results"][name] = run(args, model, schedule, intra, prior["results"][name], stock, expected, records)
        (args.output / RESULT).write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
