#!/usr/bin/env python3
"""Check native VCL5's first intra macroblock and immediate inter successor."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

from probe_au4_vcl3 import EXTENSION, REPORT, VCL2_START, VCL2_LAST, audit, probe
from replay_au4_packed_reference import HERE, build, change, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, WIDE_SCHEDULES, sparse_top
from replay_au4_vcl3_sparse import append_vectors, first
from replay_au4_vcl4_complete import RESULT as VCL4_RESULT, driver as four_driver, raster as four_raster
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY, entropy


sys.path.insert(0, str(HERE.parent / "b_au2_after_prefix"))
from test_sony_b_au2_reentry import intra_vectors, THIRD


START, MB, LAST = 16080, 16327, 16328
RESULT = "sony-b-au4-vcl5-first-intra-rtl.json"


def driver(source):
    source = four_driver(source)
    source = change(source, "constexpr unsigned fourth_vcl_end = 16079;", "constexpr unsigned fifth_vcl_start = 16080, fifth_prefix_end = 16328;")
    source = change(source, "return address == 0 || address == second_vcl_start || address == third_vcl_start || address == fourth_vcl_start;",
                    "return address == fifth_vcl_start;")
    source = change(source, "sample.x <= fourth_vcl_end", "sample.x <= fifth_prefix_end")
    source = change(source, "check(argc == 11,", "check(argc == 12,")
    source = change(source, 'count == fourth_vcl_end + 1, "expected four complete original AU4 VCLs"',
                    'count == fifth_prefix_end + 1, "expected native VCL5 through the first intra successor"')
    source = change(source, "    Predictor dut(count - 1, true);",
                    "    Predictor dut(count - 1, false);\n    const auto intra_case = read_intra(argv[11]);")
    source = change(source, "    for (unsigned address = 0; address < count; ++address) {",
                    """    for (unsigned address = fifth_vcl_start; address < count; ++address) {
        if (address == intra_case.address) {
            dut.report_prefix("INTER_PREFIX", address);
            dut.load_intra_weights(intra_case);
            dut.finish_intra(intra_case, gap);
            dut.verify_committed_edges(intra_case);
            dut.report_prefix("INTRA_PREFIX", address + 1);
            continue;
        }
        const auto published = dut.intra_publication_matches();""")
    source = change(source, "            if (address + 1 != second_vcl_start",
                    """            if (address == intra_case.address + 1) {
                const auto samples = dut.intra_publication_matches() - published;
                check(samples == 32, "next original inter macroblock did not recover the intra west edge");
                std::cout << "WITNESS_REENTRY " << address << ' ' << samples << '\\n';
                dut.report_prefix("LIVE_INTER", address + 1);
            }
            if (address + 1 != second_vcl_start""")
    return change(source, "    dut.save_prefix(argv[7], count);\n", "")


def raster(source):
    return change(four_raster(source), "rows_y = 1072, rows_c = 536", "rows_y = 1104, rows_c = 552")


def witness_entropy(source):
    source = entropy(source)
    for axis in ("x", "y"):
        source = change(source, f"left_mv_{axis} <= coded_split_8x16 ? coded_second_mv_{axis} : coded_mv_{axis};",
                        f"left_mv_{axis} <= (coded_split_8x16 || coded_split_8x8) ? coded_second_mv_{axis} : coded_mv_{axis};")
    return source


def tap_source(args, prefix, last=LAST, source_workspace=None, *, start=START, intra_mb=MB):
    source = (args.output if source_workspace is None else source_workspace) / "src"
    shutil.copytree(args.oracle / "src", source)
    coord = audit.au2.ADDRESS
    old = f"(sl->poc_lsb == 1 && {coord} >= {VCL2_START} && {coord} <= {VCL2_LAST})"
    new = f"(sl->poc_lsb == 1 && {coord} >= {start} && {coord} <= {last})"
    old_modes = "(" + " || ".join(f"{coord} == {mb}" for mb in (291, 531, 1967, 4383, 13459, 16321)) + ")"
    edited = {}
    for name, expected in json.loads((HERE / REPORT).read_text())["source_taps_sha256"].items():
        path = source / "libavcodec" / name
        require(digest(path) == expected, f"pinned FFmpeg tap changed at {name}")
        text = path.read_text()
        require(old in text, f"missing pinned source trace guard at {name}")
        text = text.replace(old, new)
        if name == "h264_cabac.c" and intra_mb is not None:
            require(text.count(old_modes) == 4, "sealed intra mode trace changed")
            targets = (intra_mb,) if isinstance(intra_mb, int) else intra_mb
            modes = "(" + " || ".join(f"{coord} == {address}" for address in targets) + ")"
            text = text.replace(old_modes, modes)
        path.write_text(text)
        edited[name] = digest(path)
    audit.au2.BASE.command(["make", "-j1"], source, args.output / "ffmpeg-build.log")
    path = args.output / "private-vcl5-source.log"
    audit.au2.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                            "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.output, path)
    return path, edited


def checked_source(args, native, checkpoint, *, last=LAST, stock_capture=None, source_workspace=None):
    prefix = args.reference / "private-original-au0-through-au5.h264"
    manifest_path = args.fixture / "packet_manifest.json"
    ffmpeg = shutil.which(args.ffmpeg)
    require(ffmpeg is not None and digest(Path(ffmpeg)) == json.loads(EXTENSION.read_text())["stock_ffmpeg_sha256"] and
            digest(prefix) == native["original_six_access_units_sha256"] and digest(manifest_path) == native["packet_manifest_sha256"],
            "expected unchanged source prefix, stock executable and packet manifest")
    source, taps = tap_source(args, prefix, last, source_workspace)
    records = probe.details(source)[4]
    require(list(records) == list(range(START, last + 1)) and
            [address for address, item in records.items() if item["NEXT_MB"][0][2]] == [MB], "unexpected original VCL5 intra prefix")
    frame = probe.stock(ffmpeg, prefix, json.loads(manifest_path.read_text()), native)[4]
    stock = dict(zip(range(START, last + 1), audit.au2.macroblocks(frame, START, last), strict=True))
    for address, record in records.items():
        require(tuple(bytes.fromhex(value) for _, value in sorted(record["RECON"])) == stock[address],
                f"instrumented and stock reconstruction differ at MB{address}")
    require({phase: values for phase, *values in records[MB]["CABAC"]} == checkpoint["cabac"] and
            {plane: sha256(raw).hexdigest() for plane, raw in zip(("Y", "Cb", "Cr"), stock[MB], strict=True)} ==
            checkpoint["stock_reconstructed_plane_sha256"], "pinned native intra checkpoint changed")
    modes = [{"stage": stage, "values": [int(value) for value in fields.split()]} for stage, fields in
             re.findall(rf"HAWKEYE_B_INTRA {MB} (\w+) ([^\n]+)", source.read_text())]
    target = records[MB]["NEXT_MB"][0]
    require(target[8] and len(modes) == 6, "source intra transform or mode record is incomplete")
    coeffs = args.output / "private-intra-levels.log"
    coeffs.write_text("".join(f"HAWKEYE_NEXT_LEVEL {THIRD.RECT.split.POC} {MB} " + " ".join(map(str, values)) + "\n"
                              for values in records[MB]["LEVEL"]))
    rows = {address: {"cabac": {phase: values for phase, *values in records[address]["CABAC"]}}
            for address in (MB - 1, MB)}
    rows[MB].update(cbp=target[7], qp=target[9], qp_delta=target[10])
    witness, = intra_vectors(args.output, rows, stock, coeffs, args.headers,
                             [{"address": MB, "transform_8x8": target[8], "modes": modes}])
    path, metadata = witness
    scaling = first.BASE.expected_from_trace(args.headers)[2][2]
    weights = []
    for category, size in ((6, 64), (1, 16), (2, 16)):
        ordered = sorted((position, weight) for matrix, _, position, weight in scaling if matrix == category)
        require([position for position, _ in ordered] == list(range(size)), "missing actual AU4 intra scaling list")
        weights.append(bytes(weight for _, weight in ordered).hex())
    fixture_lines = path.read_text().splitlines()
    edges, _, pixels, _, _ = fixture_lines[-1].split()
    fixture_lines[-1] = " ".join((edges, weights[0], pixels, weights[1], weights[2]))
    path.write_text("\n".join(fixture_lines) + "\n")
    metadata["au4_intra_scaling_list_sha256"] = [sha256(bytes.fromhex(values)).hexdigest() for values in weights]
    if stock_capture is not None:
        with stock_capture.open("xb") as output:
            for planes in audit.au2.macroblocks(frame, 0, last):
                output.write(b"".join(planes))
    return {str(address): case for address, case in records.items()}, witness, taps


def run(args, model, schedule, intra, header, records):
    name, syntax, prediction, reference, ordered = schedule
    out = args.output / name
    out.mkdir(mode=0o700)
    log = out / "model.log"
    with log.open("xb") as stream:
        result = subprocess.run([model, args.au0, args.au3, str(syntax), args.output / "private-inter-vectors.txt",
                                 args.output / "private-colocated.txt", str(LAST + 1), "-", str(prediction), str(reference),
                                 str(int(ordered)), intra], cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=90)
    lines = log.read_bytes().splitlines()
    require(result.returncode == 0, lines[-1].decode() if lines else f"witness model failed with status {result.returncode}")
    tags = {}
    for label in ("VCL_START", "INTER_PREFIX", "INTRA", "INTRA_EDGES", "INTRA_PREFIX", "WITNESS_REENTRY", "LIVE_INTER",
                  "PACKED_PEAK_CREDITS", "VCL_TOTAL"):
        values, = [list(map(int, line.split()[1:])) for line in lines if line.startswith(label.encode() + b" ")]
        tags[label] = values
    require(tags["VCL_START"] == [START, 0, 0, 9, 510, header["initial_cabac_offset"]] and
            tags["INTRA"][:4] == [MB, 384, 14, 75] and tags["INTRA_EDGES"] == [MB, 64] and
            tags["WITNESS_REENTRY"] == [LAST, 32], "native intra witness did not prove its causal edges or publication")
    for label, address in (("INTER_PREFIX", MB - 1), ("INTRA_PREFIX", MB), ("LIVE_INTER", LAST)):
        phases = dict((name, values) for name, *values in records[str(address)]["CABAC"])
        require(tags[label][:5] == [address + 1, *phases["terminate"]], f"original CABAC state differs at {label}")
    print(f"{name}: native intra, 75 causal bytes and 32 next-column edge bytes matched", flush=True)
    return {"model_log_sha256": digest(log), "checkpoints": tags}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "reference", "fixture", "headers", "sparse_workers"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    vcl4, native = (json.loads(path.read_text()) for path in (HERE / VCL4_RESULT, probe.SOURCE))
    header = native["pictures"][0]["slices"][4]
    checkpoint = json.loads(EXTENSION.read_text())["pictures"][0]["checkpoints"]["first_intra_8x8"]
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == vcl4["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse workers changed")
    args.output.mkdir(mode=0o700)
    records, (intra, metadata), taps = checked_source(args, native, checkpoint)
    append_vectors(args, header, records, args.output / "private-inter-vectors.txt", args.output / "private-colocated.txt",
                   START, LAST, complete_slice=False, l0_grid=True, omit_intra=True)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster,
                            extra_sources=(*workers, HERE / ADMISSION), source_overrides=((ENTROPY, witness_entropy),))
    require(all(value == vcl4["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {ENTROPY, "au4_vcl_raster.inc", "sony_b_intra_tb.cpp"}), "intra witness changed another sealed RTL source")
    result = {"schema": "hawkeye-sony-au4-vcl5-first-intra-rtl-v1", "physical": False, "original_au": 4,
              "standalone_slice_prefix": [START, LAST], "prior_vcl4_rtl_sha256": digest(HERE / VCL4_RESULT),
              "source_extension_sha256": digest(EXTENSION), "source_taps_sha256": taps,
              "slice_cabac_payload_sha256": header["cabac_payload_sha256"],
              "stock_intra_plane_sha256": checkpoint["stock_reconstructed_plane_sha256"],
              "intra_vector_sha256": digest(intra), "intra": metadata, "compiled_sources_sha256": compiled, "results": {}}
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        result["results"][name] = run(args, model, schedule, intra, header, records)
        (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
