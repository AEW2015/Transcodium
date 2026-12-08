#!/usr/bin/env python3
"""Verify Sony AU2 B from its native start through the first two-edge intra handoff."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_sony_b_au2_prefix import AU2, AU2_SOURCE, DETAIL, HERE, LIMIT, REPORT, ROWS, digest, require, stock_macroblocks
import test_sony_b_later_vcls as au1
from stage_au2_prefix import stage


BASE, THIRD = au1.BASE, au1.third


def build(args, seal):
    direct = THIRD.RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.third_work, args.luma4_work, args.span_work, args.intra_work, args.dispatch_work, args.raster_work,
              args.grid_work, THIRD.P_STAGE, THIRD.prior.INTER / "intra_chroma", direct.RECON, direct.NEXT,
              BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first", BASE.SYNTAX / "intra8_two_edges",
              BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, THIRD.RECT.split.prior.QPEL,
              THIRD.RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in seal["compiled_sources_sha256"].items():
        matches = [folder / name for folder in lookup if (folder / name).is_file() and digest(folder / name) == expected]
        require(matches, f"sealed original B source differs: {name}")
        sources[name] = matches[0]
    driver = stage(sources.pop(f"{THIRD.TOP}.cpp"), sources.pop("b_intra_case.inc"), sources.pop("b_intra_predict.inc"), args.work)
    lint = args.work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    environment = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", args.work / "obj",
                        "--top-module", THIRD.TOP, f"-I{BASE.row.CABAC}", lint, driver,
                        *(path for path in sources.values() if path.suffix != ".svh")], env=environment(verilator),
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    files = [*sources.values(), driver, lint, args.work / "b_intra_case.inc", args.work / "b_intra_predict.inc"]
    return args.work / "obj" / f"V{THIRD.TOP}", {file.name: digest(file) for file in files}


def inter_vectors(work, header, rows, stock, detail, payload, headers):
    _, _, matrices, offsets = BASE.trace_sources(headers)
    weights = sorted((pos, value) for matrix, _, pos, value in BASE.expected_from_trace(headers)[3][2] if matrix == 3)
    require([pos for pos, _ in weights] == list(range(16)), "missing native B 4x4 scaling list")
    matrices = (matrices[3][7], bytes(value for _, value in weights), matrices[3][4], matrices[3][5])
    underlying = work / "private-inter-layout.txt"
    au1.vectors(underlying, {**header, "raw_slice_type": 6}, rows, stock, detail, payload, matrices, offsets[3])
    path = work / "private-native-au2-inter.txt"
    with underlying.open() as original, path.open("x") as output:
        for index, row in enumerate(rows):
            legacy_au, line = next(original).split(maxsplit=1)
            require(legacy_au == "1", "unexpected shared B vector header")
            output.write(f"{AU2} {line}")
            coefficient_slots = 26 if row["cbp"] & 15 and not row["transform_8x8"] else 14
            remaining = len(row["mvd_context_updates"]) + 8 + (index == 0) + coefficient_slots
            for _ in range(remaining):
                output.write(next(original))
        require(not original.read(1), "shared B vector length differs")
    underlying.unlink()
    return path


def intra_vector(work, rows, stock, detail, headers, boundary):
    address = boundary["address"]
    require(address == LIMIT and boundary["reasons"] == ["intra_8x8_handoff"], "unexpected first intra boundary")
    phases = rows[address]["cabac"]
    modes = [item["values"][-1] for item in boundary["intra_modes"] if item["stage"] == "luma"]
    transform, = [item["values"] for item in boundary["intra_modes"] if item["stage"] == "transform"]
    chroma, = [item["values"] for item in boundary["intra_modes"] if item["stage"] == "chroma"]
    require(len(modes) == 4 and phases["terminate"][3] == 0, "incomplete native I_8x8 mode or termination trace")
    mode_word = sum(modes[2 * (y // 2) + x // 2] << (4 * (4 * y + x)) for y in range(4) for x in range(4))
    luma, cb, cr = stock[address]
    tiled = b"".join(luma[16 * r + x:16 * r + x + 8] for y in (0, 8) for x in (0, 8) for r in range(y, y + 8))
    above, west, above_right, above_left = (stock[index] for index in (address - 240, address - 1, address - 239, address - 241))
    edges = (above[0][-16:] + west[0][15::16] + above_right[0][-16:-8] + above[1][-8:] + west[1][7::8] +
             above[2][-8:] + west[2][7::8] + bytes(plane[-1] for plane in above_left))
    weights = []
    for category, size in ((6, 64), (1, 16), (2, 16)):
        raster = sorted((position, weight) for matrix, _, position, weight in BASE.expected_from_trace(headers)[3][2] if matrix == category)
        require([position for position, _ in raster] == list(range(size)), "missing native I_8x8 scaling list")
        weights.append(bytes(weight for _, weight in raster))
    levels, _ = THIRD.RECT.split.prior.samples(detail)
    cbp = rows[address]["cbp"]
    path = work / "private-native-au2-intra.txt"
    with path.open("x") as output:
        print(address, cbp & 15, cbp >> 4, chroma[-2], rows[address]["qp"], rows[address]["qp_delta"], f"{mode_word:x}", file=output)
        print(*phases["skip"], file=output)
        for state in (rows[address - 1]["cabac"]["terminate"], phases["type"], transform, chroma,
                      phases["qp"], phases["residual"], phases["terminate"]):
            print(*state[:3], file=output)
        for block in BASE.block_references(levels[address], THIRD.RECT.split.POC, cbp):
            print(*block, file=output)
        print(edges.hex(), weights[0].hex(), (tiled + cb + cr).hex(), weights[1].hex(), weights[2].hex(), file=output)
    return path, {"luma_modes": modes, "chroma_mode": chroma[-2], "causal_edge_samples_sha256": sha256(edges).hexdigest()}


def replay(args, executable, inter, intra, header, rows, boundary, flags):
    observations = []
    for gap in (0, 3):
        log = args.work / f"gaps-{gap}.log"
        command = [executable, args.reference, str(gap), str(boundary - 1), inter]
        if intra:
            command.append(intra)
        with log.open("x") as output:
            subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, check=True, timeout=300)
        address, stats, active, inter_end, intra_end = 0, Counter(), None, None, None
        intra_pixels, intra_edges, inter4 = 0, 0, []
        for line in log.read_bytes().splitlines():
            tag, *fields = line.split()
            if tag == b"VCL_START":
                active = list(map(int, fields))
                require(address == 0 and active == [0, 0, 0, 9, 510, header["initial_cabac_offset"]], "native AU2 CABAC start differs")
            elif tag == b"INTER_PREFIX":
                inter_end = list(map(int, fields))
                require(address == boundary and inter_end[:5] == [boundary, *rows[boundary - 1]["cabac"]["terminate"]],
                        "native AU2 inter prefix CABAC checkpoint differs")
            elif tag == b"INTRA":
                mb, intra_pixels, slots, edge_inputs, stalls = map(int, fields)
                require(inter_end and (mb, intra_pixels, slots, edge_inputs) == (boundary, 384, 14, 75) and bool(stalls) == bool(gap),
                        "native AU2 I_8x8 reconstruction or stalls differ")
            elif tag == b"INTRA_EDGES":
                mb, intra_edges = map(int, fields)
                require((mb, intra_edges) == (boundary, 64), "native AU2 I_8x8 edge publication differs")
            elif tag == b"INTRA_PREFIX":
                intra_end = list(map(int, fields))
                require(intra_pixels and intra_edges and intra_end[:5] == [boundary + 1, *rows[boundary]["cabac"]["terminate"]],
                        "native AU2 intra CABAC terminate-zero checkpoint differs")
            elif tag == b"INTER4":
                mb, blocks, left, top = map(int, fields)
                require(mb == address and blocks == 26 and (left, top) == flags[mb], "native AU2 inter4 slots or edges differ")
                inter4.append(mb)
            else:
                au, mb, pixels, commits, fetches, clamps, tail, *stalls = map(int, (tag, *fields))
                row = rows[address]
                require(active and (au, mb, pixels, commits) == (AU2, address, 384, len(row["mvd_context_updates"])) and
                        (not row["skipped"] or tail == 0) and len(stalls) == 4 and (all(stalls) if gap else not any(stalls)),
                        f"native AU2 macroblock comparison differs at {address}")
                stats.update(dict(zip(THIRD.prior.COUNTERS, (pixels, pixels, fetches, clamps, commits, tail), strict=True)))
                address += 1
        require(address == boundary and active and inter_end and bool(intra_end) == bool(intra) and inter4 == list(flags),
                "incomplete native AU2 replay")
        for checkpoint in (item for item in (inter_end, intra_end) if item):
            require((checkpoint[1] + 7) // 8 <= checkpoint[-1] <= header["cabac_payload_bytes"], "native AU2 source byte count differs")
        observations.append({"gap_cycles": gap, "inter_macroblocks": address, "inter": dict(stats),
                             "stock_matched_i420_samples": stats["reconstruction_samples"] + intra_pixels,
                             "native_start": active, "inter_prefix_checkpoint": inter_end, "intra_prefix_checkpoint": intra_end,
                             "intra_causal_edge_samples": 75 if intra_pixels else 0, "intra_committed_edge_samples": intra_edges,
                             "verilator_log_sha256": digest(log)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "oracle", "fixture", "headers", "prefix", "reference", "third_work", "grid_work", "raster_work",
                 "dispatch_work", "intra_work", "span_work", "luma4_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--inter-only", action="store_true")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    original = json.loads(AU2_SOURCE.read_text())
    proof_path = args.oracle / REPORT
    proof = json.loads(proof_path.read_text())
    manifest_path, detail, detailed_rows = args.fixture / "packet_manifest.json", args.oracle / DETAIL, args.oracle / ROWS
    manifest = json.loads(manifest_path.read_text())
    require(digest(proof_path) == digest(HERE / REPORT) and proof["source_index_sha256"] == digest(AU2_SOURCE) and
            digest(detail) == proof["normalized_trace_sha256"] and digest(detailed_rows) == proof["detailed_rows_sha256"] and
            digest(manifest_path) == original["packet_manifest_sha256"] and digest(args.prefix) == original["source_prefix_sha256"] and
            digest(args.reference) == original["required_local_au0_i420_sha256"], "expected sealed original AU2 source and AU0 reference")
    header, stop = original["slices"][0], proof["supported_inter_prefix_macroblocks"]
    rows = json.loads(detailed_rows.read_text())
    order = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    stock = stock_macroblocks(args.ffmpeg, args.prefix, order, original["stock_au2_i420_sha256"])
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": AU2, "first_mb": 0})
    cabac = rbsp[header["cabac_rbsp_byte_offset"]:]
    require(len(cabac) == header["cabac_payload_bytes"] and sha256(cabac).hexdigest() == header["cabac_sha256"], "original AU2 VCL bytes differ")
    inter = inter_vectors(args.work, header, rows[:stop], stock[:stop], detail, cabac, args.headers)
    intra, intra_case = None, None
    if not args.inter_only and proof["first_transition"]["reasons"] == ["intra_8x8_handoff"]:
        intra, intra_case = intra_vector(args.work, rows, stock, detail, args.headers, proof["first_transition"])
    flags = THIRD.edge_flags(rows[:stop], detail, set(proof["inter4_addresses"]))
    seal = json.loads(au1.THIRD_PROOF.read_text())
    executable, compiled = build(args, seal)
    observations = replay(args, executable, inter, intra, header, rows, stop, flags)
    result = {"native_au": AU2, "physical_hardware": False, "checkpoint_seeded": False, "native_first_mb": 0,
              "native_last_mb": stop if intra else stop - 1, "native_vcl_fully_consumed": False, "first_transition": intra_case,
              "required_au0_i420_sha256": digest(args.reference), "source_prefix_audit_sha256": digest(proof_path),
              "available_original_vcl_sha256": sha256(cabac).hexdigest(), "inter_vectors_sha256": digest(inter),
              "intra_vector_sha256": digest(intra) if intra else None, "compiled_sources_sha256": compiled, "observations": observations}
    output = args.work / "sony-b-au2-prefix-rtl.json"
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
