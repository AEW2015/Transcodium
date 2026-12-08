#!/usr/bin/env python3
"""Verify the complete original third B VCL and its positive CABAC terminator."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_b_full_third import BOUNDARY, COUNT, FULL, HERE, LAST, LOG, PICTURE, SOURCE, SPAN, START, boundary
from stage_b_inter_luma4 import P_STAGE, change
import test_sony_b_intra_span as prior


BASE, RECT, TOP = prior.BASE, prior.RECT, prior.TOP
SEALED = BOUNDARY / "sony-b-inter-luma4.json"


def stage_driver(source, work):
    text = change(source.read_text(), "constexpr unsigned last_macroblock = 8915;",
                  f"constexpr unsigned last_macroblock = {LAST};")
    text = change(text, "const bool original_terminates = sample.x + 1 == second_slice_start || sample.x + 1 == third_slice_start;",
                  """const bool original_terminates = sample.x + 1 == second_slice_start || sample.x + 1 == third_slice_start ||
                    sample.x == last_macroblock;""")
    marker = "        unsigned blocks = 0, reconstructed = 0, tail_commits = 0;"
    text = change(text, marker, marker + "\n        unsigned left_luma4 = 0, top_luma4 = 0;")
    marker = "                if (sample.x == 8914) {"
    text = change(text, marker, """                if (dut.luma_transform4) {
                    left_luma4 = dut.left_luma4_coded;
                    top_luma4 = dut.top_luma4_coded;
                }
""" + marker)
    text = change(text, """        if (sample.x == 8914) {
            check(blocks == 26 && sample.direction == 4, "first native B inter4 did not retire 26 Direct residual slots");
            std::cout << "INTER4 " << sample.x << ' ' << blocks << " 15 15\\n";
        }""",
                  """        if (!sample.transform && (sample.cbp & 15)) {
            check(blocks == 26, "native B inter4 did not retire all 26 residual slots");
            std::cout << "INTER4 " << sample.x << ' ' << blocks << ' ' << left_luma4 << ' ' << top_luma4 << '\\n';
        }
        if (sample.x == last_macroblock) {
            std::cout << "VCL_END " << sample.x << ' ' << dut.bits_read << ' ' << dut.cod_range << ' '
                      << dut.cod_offset << ' ' << unsigned(dut.end_of_slice) << ' ' << bytes_accepted + 8 << '\\n';
        }""")
    path = work / source.name
    path.write_text(text)
    return path


def build(args, receipt):
    direct = RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.luma4_work, args.span_work, args.intra_work, args.dispatch_work, args.raster_work, args.grid_work,
              P_STAGE, prior.INTER / "intra_chroma", direct.RECON, direct.NEXT, BASE.MVD, BASE.MOTION, BASE.SYNTAX,
              BASE.SYNTAX / "native_first", BASE.SYNTAX / "intra8_two_edges", BASE.AVC, BASE.AVC / "residual",
              BASE.row.CABAC, RECT.split.prior.QPEL, RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in receipt["compiled_sources_sha256"].items():
        matched = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matched, f"sealed B 4x4 source differs: {name}")
        sources[name] = matched[0]
    work = args.work
    staged = [stage_driver(sources.pop(f"{TOP}.cpp"), work)]
    for name in ("b_intra_case.inc", "b_intra_predict.inc"):
        shutil.copyfile(sources.pop(name), work / name)
    staged.extend(path for path in sources.values() if path.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", work / "obj",
                        "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *staged], env=env(verilator),
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    staged.extend(path for path in sources.values() if path.suffix == ".svh")
    staged.extend(work / name for name in ("b_intra_case.inc", "b_intra_predict.inc"))
    return work / "obj" / f"V{TOP}", {path.name: BASE.digest(path) for path in staged}


def edge_flags(rows, source_log, inter4):
    levels, _ = RECT.split.prior.samples(source_log)
    right, bottom, expected = [], [], {}
    for index, row in enumerate(rows):
        cbp = row["cbp"]
        address = row["mb_address"]
        left_flags = right[index - 1] if row["mb_x"] else 0
        top_flags = bottom[index - boundary.COLUMNS] if index >= boundary.COLUMNS else 0
        if address in inter4:
            expected[address] = (left_flags, top_flags)
            blocks = prior.luma4_references(levels[index], RECT.split.POC, cbp)
            right.append(sum(blocks[block][0] << pos for pos, block in enumerate((5, 7, 13, 15))))
            bottom.append(sum(blocks[block][0] << pos for pos, block in enumerate((10, 11, 14, 15))))
        else:
            right.append((3 if cbp & 2 else 0) | (12 if cbp & 8 else 0))
            bottom.append((3 if cbp & 4 else 0) | (12 if cbp & 8 else 0))
    return expected


def replay(args, executable, stimulus, rows, previous, source, flags, window):
    intra = args.intra_work / "private-b-native-intra-vector.txt"
    BASE.require(BASE.digest(intra) == prior.INTRA_VECTOR_SHA256, "sealed original intra vector changed")
    observations = []
    for gap, baseline in zip((0, 3), previous["observations"], strict=True):
        log = args.work / f"gaps-{gap}.log"
        with log.open("x") as output:
            subprocess.run([executable, args.reference, str(gap), intra, stimulus], stdout=output,
                           stderr=subprocess.STDOUT, check=True, timeout=720)
        lines = log.read_bytes().splitlines(keepends=True)
        prefix_lines = baseline["verified_macroblocks"] + 2
        BASE.require(sha256(b"".join(lines[:prefix_lines])).hexdigest() == baseline["verilator_log_sha256"],
                     "complete B replay changed the sealed MB7920–8915 log")
        stats, tested, intra_tested, ended = Counter(), [], False, None
        address = START
        for line in lines:
            fields = line.split()
            if fields[0] == b"INTRA":
                mb, pixels, blocks, inputs, stalls = map(int, fields[1:])
                BASE.require((address, mb, pixels, blocks, inputs) == (SPAN.TARGET, SPAN.TARGET, 384, 14, 32) and
                             bool(stalls) == bool(gap), "original embedded I_8x8 results changed")
                intra_tested = True
                address += 1
            elif fields[0] == b"INTRA_EDGES":
                BASE.require(tuple(map(int, fields[1:])) == (SPAN.TARGET, 64), "original B intra edge publication changed")
            elif fields[0] == b"INTER4":
                mb, blocks, left, top = map(int, fields[1:])
                BASE.require(address == mb and blocks == 26 and (left, top) == flags[mb],
                             f"native luma4 residual count or causal coded flags changed at MB {address}")
                tested.append({"address": mb, "residual_slots": blocks, "left_cbf": left, "top_cbf": top})
            elif fields[0] == b"VCL_END":
                ended = list(map(int, fields[1:]))
                BASE.require(address == LAST and ended == [LAST, *source["native_terminate"], len(window)],
                             "original third-VCL end state or byte drain differs")
            else:
                au, mb, pixels, mvd, fetches, clamps, tail, *stalls = map(int, fields)
                row = rows[address - START]
                BASE.require((au, mb, pixels, mvd) == (PICTURE.NATIVE_AU, address, 384, len(row["mvd_context_updates"])) and
                             (not row["skipped"] or tail == 0) and (all(stalls) if gap else not any(stalls)),
                             f"native B inter comparison differs at MB {address}")
                stats.update(dict(zip(prior.COUNTERS, (pixels, pixels, fetches, clamps, mvd, tail), strict=True)))
                address += 1
        BASE.require(address == LAST + 1 and intra_tested and ended and
                     [item["address"] for item in tested] == source["inter4_addresses"],
                     "original full third VCL has incomplete macroblock or inter4 coverage")
        observations.append({"gap_cycles": gap, "macroblocks": COUNT, "inter": dict(stats),
                             "total_reconstruction_samples": COUNT * 384, "native_terminate_and_bytes": ended,
                             "inter4_macroblocks": tested, "sealed_prefix_log_sha256": baseline["verilator_log_sha256"],
                             "verilator_log_sha256": BASE.digest(log)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "grid_work", "raster_work",
                 "dispatch_work", "intra_work", "span_work", "luma4_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    audit_path = HERE / SOURCE
    audit = json.loads(audit_path.read_text())
    prior_proof = json.loads(SEALED.read_text())
    inventory_path = args.oracle_work / FULL
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    original_reference = json.loads(RECT.split.DIRECT.toprow.SEALED.read_text())
    picture = json.loads(SPAN.narrow.SOURCE.read_text())
    BASE.require(BASE.digest(inventory_path) == audit["source_inventory_sha256"] and
                 BASE.digest(SEALED) == audit["b_inter4_prefix_sha256"] and BASE.digest(args.prefix) == picture["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == original_reference["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == original_reference["native_reference_i420_sha256"],
                 "expected sealed original B inputs and inter4 prefix")
    identity = PICTURE.picture_headers(args.headers, args.fixture, manifest)[2]
    rows = json.loads(inventory_path.read_text())
    stock = SPAN.stock_span(args.ffmpeg, args.prefix, manifest, count=COUNT)
    weights = sorted((pos, value) for matrix, _, pos, value in BASE.expected_from_trace(args.headers)[3][2] if matrix == 3)
    BASE.require([pos for pos, _ in weights] == list(range(16)), "missing original B inter luma4 scaling matrix")
    luma4 = bytes(value for _, value in weights)
    bound = {"native_window_bytes": prior_proof["cabac_window_bytes"], "native_window_sha256": prior_proof["cabac_window_sha256"]}
    stimulus, window = prior.vectors(args, rows, manifest, stock, identity, bound, oracle_log=LOG, luma4_weights=luma4, complete_vcl=True)
    BASE.require(sha256(window).hexdigest() == identity["cabac_rbsp_payload_sha256"],
                 "complete replay must consume the entire native VCL CABAC payload")
    flags = edge_flags(rows, args.oracle_work / LOG, audit["inter4_addresses"])
    executable, compiled = build(args, prior_proof)
    observations = replay(args, executable, stimulus, rows, prior_proof, audit, flags, window)
    output = args.work / "sony-b-full-third-vcl.json"
    output.write_text(json.dumps({"native_au": PICTURE.NATIVE_AU, "physical_hardware": False, "checkpoint_seeded": False,
                                  "first_mb": START, "last_mb": LAST, "single_slice_start_per_schedule": True,
                                  "native_terminate": audit["native_terminate"], "native_vcl_header": identity,
                                  "cabac_payload_bytes": len(window), "cabac_payload_sha256": sha256(window).hexdigest(),
                                  "source_inventory_sha256": BASE.digest(audit_path), "sealed_prefix_rtl_sha256": BASE.digest(SEALED),
                                  "compiled_sources_sha256": compiled, "observations": observations}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
