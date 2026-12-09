#!/usr/bin/env python3
"""Join the original AU4 slices through their first coded L0 B_8x8 checkpoint."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from probe_au4_vcl3 import EXTENSION, REPORT, VCL2_START, VCL2_LAST, audit, probe
from replay_au4_packed_reference import HERE, MB_TAGS, build, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, WIDE_SCHEDULES, sparse_top
from replay_au4_vcl3_sparse import RESULT as PRIOR_NAME, append_vectors, first
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY, START, LAST, driver, entropy, raster


RESULT = "sony-b-au4-vcl4-l0-grid-rtl.json"
DIRECTED = HERE / "sony-b-au4-vcl4-grid-prediction.json"


def tap_source(args, prefix):
    source = args.output / "src"
    shutil.copytree(args.oracle / "src", source)
    coord = audit.au2.ADDRESS
    old = f"(sl->poc_lsb == 1 && {coord} >= {VCL2_START} && {coord} <= {VCL2_LAST})"
    new = f"(sl->poc_lsb == 1 && {coord} >= {START} && {coord} <= {LAST})"
    hashes = {}
    for name, expected in json.loads((HERE / REPORT).read_text())["source_taps_sha256"].items():
        path = source / "libavcodec" / name
        require(digest(path) == expected, f"pinned VCL2 FFmpeg tap changed at {name}")
        text = path.read_text()
        require(old in text, f"sealed FFmpeg trace guard missing in {name}")
        path.write_text(text.replace(old, new))
        hashes[name] = digest(path)
    audit.au2.BASE.command(["make", "-j1"], source, args.output / "ffmpeg-build.log")
    log = args.output / "private-vcl4-prefix.log"
    audit.au2.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                            "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.output, log)
    return log, hashes


def checked_source(args, native, header, checkpoint, directed):
    prefix = args.reference / "private-original-au0-through-au5.h264"
    manifest = args.fixture / "packet_manifest.json"
    ffmpeg = shutil.which(args.ffmpeg)
    require(ffmpeg is not None and digest(Path(ffmpeg)) == json.loads(EXTENSION.read_text())["stock_ffmpeg_sha256"] and
            digest(prefix) == native["original_six_access_units_sha256"] and digest(manifest) == native["packet_manifest_sha256"],
            "expected unchanged original six-AU prefix, stock FFmpeg and packet manifest")
    trace, source_hashes = tap_source(args, prefix)
    records = probe.details(trace)[4]
    require(list(records) == list(range(START, LAST + 1)), "incomplete VCL4 source prefix")
    frame = probe.stock(ffmpeg, prefix, json.loads(manifest.read_text()), native)[4]
    stock = audit.au2.macroblocks(frame, 0, LAST)
    for address, record in records.items():
        require(tuple(bytes.fromhex(value) for _, value in sorted(record["RECON"])) == stock[address],
                f"instrumented and stock reconstruction differ at MB{address}")
        mb, = record["NEXT_MB"]
        require(not mb[2] and bool(mb[6]) == (address == LAST) and len(record["NEXT_GRID"]) == 16 and
                all(cell[0] == 0 and cell[2:4] == [0, 65536] for cell in record["NEXT_GRID"]),
                f"unexpected source motion topology at MB{address}")
    grid = records[LAST]
    require({name: values for name, *values in grid["CABAC"]} == checkpoint["cabac"] and
            grid["SLICE_SUB"] == checkpoint["native_subparts"] and
            [sha256(bytes.fromhex(value)).hexdigest() for _, value in sorted(grid["PRED"])] == directed["prediction_plane_sha256"] and
            header["cabac_payload_sha256"] == checkpoint["slice_cabac_payload_sha256"],
            "original first coded L0 grid fixture changed")
    stock_path = args.output / "private-stock-prefix-macroblocks.i420"
    with stock_path.open("xb") as output:
        for planes in stock:
            output.write(b"".join(planes))
    normalized = json.dumps(records, separators=(",", ":")).encode()
    return {str(address): case for address, case in records.items()}, digest(stock_path), sha256(normalized).hexdigest(), source_hashes


def run(args, model, schedule, expected, previous, header, stock_sha, grid_contexts):
    name, syntax, prediction, reference, ordered = schedule
    out = args.output / name
    out.mkdir(mode=0o700)
    log, raw = out / "model.log", out / "decoded-through-mb13806-macroblocks.i420"
    resources = out / "resources.txt"
    with log.open("xb") as stream:
        result = subprocess.run(["/usr/bin/time", "-f", "seconds=%e maxrss_kib=%M", "-o", resources, model,
                                 args.au0, args.au3, str(syntax), args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                                 str(LAST + 1), raw, str(prediction), str(reference), str(int(ordered))],
                                cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=1500)
    lines = log.read_bytes().splitlines()
    require(result.returncode == 0, lines[-1].decode() if lines else f"model failed with status {result.returncode}")
    prior_log = args.vcl3 / name / log.name
    prior_motion = prior_log.parent / "au4-raster-direct.log"
    motion = out / prior_motion.name
    require(digest(prior_log) == previous["verilator_log_sha256"] and digest(prior_motion) == previous["combined_direct_log_sha256"],
            "prior sealed three-VCL replay artifacts changed")
    prefix = prior_log.read_bytes().splitlines()[:-2]
    require(lines[:len(prefix)] == prefix and motion.read_bytes().startswith(prior_motion.read_bytes()),
            "new grid path changed the sealed three-VCL syntax, cycle counts or reference state")
    extra_motion = out / "vcl4-direct.log"
    extra_motion.write_bytes(motion.read_bytes()[prior_motion.stat().st_size:])
    direct = first.check_neighbors(extra_motion, expected[240:])
    require(digest(raw) == stock_sha and raw.stat().st_size == (LAST + 1) * 384,
            "joined original macroblock prefix differs from stock in reconstruction")
    _, count, total = lines[-1].decode().split()
    previous_cycles, = [int(line.split()[1]) for line in lines if line.startswith(b"PACKED_THIRD_CYCLES ")]
    peak, = [int(line.split()[1]) for line in lines if line.startswith(b"PACKED_PEAK_CREDITS ")]
    start, = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"VCL_START 12000 ")]
    grid, = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"L0_GRID ")]
    last_state, = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"FIRST_ROW_END 13807 ")]
    read_beats = [int(fields[6]) for line in lines[len(prefix):] if (fields := line.split())[0] in MB_TAGS]
    require(int(count) == LAST + 1 and previous_cycles == previous["combined_cycles"] and
            len(read_beats) == LAST - START + 1 and 1 <= peak <= 4 and (not ordered or peak == 4),
            "joined prefix retirement or reference credit coverage differs")
    require(start == [START, 0, 0, 9, 510, header["initial_cabac_offset"]] and
            grid == [LAST, 12, grid_contexts, 0x2115, -6, 22, -12, 16, -12, 22, -12, 18] and
            last_state[:5] == [LAST + 1, 42857, 484, 261, 0], "original L0 B_8x8 or CABAC prefix state differs")
    print(f"{name}: complete first L0 grid at MB{LAST}; VCL4 prefix {int(total) - previous_cycles:,} cycles", flush=True)
    return {"cycles_through_vcl3": previous_cycles, "vcl4_prefix_cycles": int(total) - previous_cycles,
            "total_cycles": int(total), "prefix_macroblocks": len(read_beats), "prefix_raster_direct_candidates": direct,
            "prefix_aligned_32_byte_beats": sum(read_beats), "peak_credits": peak, "vcl4_restart": start, "l0_grid": grid,
            "nonterminal_prefix_state": last_state, "decoded_prefix_sha256": digest(raw), "verilator_log_sha256": digest(log),
            "resources": resources.read_text().strip()}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "reference", "fixture", "headers", "vcl3", "sparse_workers"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--schedule", choices=("zero-gaps", "ordered-refills-with-syntax-stalls"))
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    prior, directed, native = (json.loads(path.read_text()) for path in (HERE / PRIOR_NAME, DIRECTED, probe.SOURCE))
    header = native["pictures"][0]["slices"][3]
    checkpoint = json.loads(EXTENSION.read_text())["pictures"][0]["checkpoints"]["first_coded_grid"]
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == prior["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse RTL workers changed")
    args.output.mkdir(mode=0o700)
    records, stock_sha, trace_sha, source_hashes = checked_source(args, native, header, checkpoint, directed)
    for name, key, destination in (("private-au4-vcl1-vcl2-vcl3-vectors.txt", "input_vectors_sha256", "private-vectors.txt"),
                                   ("private-au3-colocated-vcl1-vcl2-vcl3.txt", "colocated_vectors_sha256", "private-colocated.txt")):
        path = args.vcl3 / name
        require(digest(path) == prior[key], f"sealed original three-VCL vectors changed at {name}")
        shutil.copyfile(path, args.output / destination)
    expected = append_vectors(args, header, records, args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                              START, LAST, complete_slice=False, l0_grid=True)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster, extra_sources=(*workers, HERE / ADMISSION),
                            source_overrides=((ENTROPY, entropy),))
    require(all(value == prior["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {ENTROPY, ADMISSION, "au4_vcl_raster.inc", "sony_b_intra_tb.cpp"}), "new admission changed an unrelated source")
    report = {"schema": "hawkeye-sony-au4-vcl4-prefix-l0-grid-rtl-v1", "physical": False, "source_au": 4, "last_macroblock": LAST,
              "prior_vcl3_sha256": digest(HERE / PRIOR_NAME), "directed_grid_sha256": digest(DIRECTED),
              "original_vcl4_cabac_payload_sha256": header["cabac_payload_sha256"], "ffmpeg_source_taps_sha256": source_hashes,
              "source_prefix_trace_sha256": trace_sha, "stock_macroblock_prefix_i420_sha256": stock_sha,
              "stock_macroblock_prefix_i420_bytes": (LAST + 1) * 384, "compiled_sources_sha256": compiled,
              "rtl_build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(), "results": {}}
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        if args.schedule and name != args.schedule:
            continue
        report["results"][name] = run(args, model, schedule, expected, prior["results"][name], header, stock_sha,
                                      len(records[str(LAST)]["MVD_CONTEXT"]))
        (args.output / RESULT).write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
