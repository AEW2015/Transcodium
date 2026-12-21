#!/usr/bin/env python3
"""Check the native B slice-3 prefix after the I_8x8 handoff through MB8913."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_b_intra_span import CONTINUOUS, COUNT, COLUMNS, FULL, HERE, INTRA, LAST, PROBE_LOG, SOURCE, START, TARGET, narrow, stock_span
from test_sony_b_intra import BASE, COUNTERS, INTER, RECT, TOP
from stage_b_intra import change


PREFIX = INTRA / "sony-b-intra.json"
INTRA_VECTOR_SHA256 = "4c93afd191a18fd0d4d60bb69dd1aa5aa21fdf2534f3d0e3ed0d4d9cc84575a1"
ORIGINS = {"16x16": ((0, 0),), "16x8": ((0, 0), (0, 2)),
           "8x16": ((0, 0), (2, 0)), "8x8": ((0, 0), (2, 0), (0, 2), (2, 2))}
INTRA_CELL = (-1, (0, 0), (0, 0))


def scan(x, y):
    return 8 * (y // 2) + 4 * (x // 2) + 2 * (y % 2) + x % 2


def motion_record(row, retired):
    address = row["mb_address"]
    index, column = address - START, row["mb_x"]
    geometry, = (shape for shape in ORIGINS if row[f"partition_{shape}"])
    direct = bool(row["direct"])
    width = 2 if geometry in ("8x16", "8x8") else 4
    height = 2 if geometry in ("16x8", "8x8") else 4
    original = {cell["subblock"]: cell for cell in row["motion_grid"]}
    internal = {}

    def neighbor(x, y):
        if y < 0:
            if index < COLUMNS:
                return None
            above = index - COLUMNS
            if x < 0:
                return retired[above - 1][scan(3, 3)] if column else None
            if x == 4:
                return retired[above + 1][scan(0, 3)] if column < COLUMNS - 1 else None
            return retired[above][scan(x, 3)]
        if x < 0:
            return retired[index - 1][scan(3, y)] if column else None
        return internal.get(scan(x, y)) if x < 4 else None

    def ref(candidate):
        return candidate[0] if candidate is not None else -2

    def mv(candidate):
        return candidate[1] if candidate is not None else (0, 0)

    BASE.require(len(original) == 16 and (not direct or geometry == "16x16") and
                 len(row["coded_motion"]) == (0 if direct else len(ORIGINS[geometry])), f"unexpected B shape at MB {address}")
    partitions = []
    for part, (x, y) in enumerate(ORIGINS[geometry]):
        a, b, c, d = neighbor(x - 1, y), neighbor(x, y - 1), neighbor(x + width, y - 1), neighbor(x - 1, y - 1)
        candidates = (a, b, c if c is not None else d)
        matching = [candidate for candidate in candidates if ref(candidate) == 0]
        preferred = (1, 0)[part] if geometry == "16x8" else (0, 2)[part] if geometry == "8x16" else None
        if preferred is not None and ref(candidates[preferred]) == 0:
            pred = mv(candidates[preferred])
        elif len(matching) == 1:
            pred = mv(matching[0])
        else:
            pred = tuple(sorted(axis)[1] for axis in zip(*map(mv, candidates), strict=True))
        if direct:
            delta = (0, 0)
            BASE.require(matching and not row["mvd_context_updates"], f"original Direct syntax changed at MB {address}")
            if "direct_neighbors" in row:
                observed = [item for item in row["direct_neighbors"] if item["list"] == 1]
                relevant = (a, b, c, d) if c is None else (a, b, c)
                BASE.require(all((item["reference"], tuple(item["mv_qpel"])) == (ref(causal), mv(causal))
                                 for item, causal in zip(observed[:len(relevant)], relevant, strict=True)),
                             f"original Direct neighbor presence or L1 state differs at MB {address}")
        else:
            source = row["coded_motion"][part]
            delta = source["mvd_x_qpel"], source["mvd_y_qpel"]
            abs_sum = tuple(sum(cell[2][axis] for cell in (a, b) if cell is not None) for axis in range(2))
            BASE.require(source["list"] == 1 and source["subblock"] == scan(x, y) and
                         (source["predict_x_qpel"], source["predict_y_qpel"]) == pred and
                         (source["neighbor_abs_x"], source["neighbor_abs_y"]) == abs_sum,
                         f"original causal MVD predictor differs at MB {address} partition {part}")
        absolute = tuple(left + right for left, right in zip(pred, delta, strict=True))
        magnitude = tuple(min(abs(value), 70) for value in delta)
        partitions.append(delta + absolute)
        for by in range(y, y + height):
            for bx in range(x, x + width):
                cell = scan(bx, by)
                sample = original[cell]
                BASE.require((sample["list"], sample["ref_idx"], sample["ffmpeg_ref_poc"],
                              sample["mv_x_qpel"], sample["mv_y_qpel"]) == (1, 0, 65536, *absolute),
                             f"original resolved L1 motion differs at MB {address}")
                internal[cell] = (0, absolute, magnitude)
    return geometry, partitions, internal


def luma4_references(levels, poc, cbp):
    coefficients = [[0] * 64 for _ in range(16)]
    masks = [0] * 16
    scan_order = BASE.zigzag(4)
    for (frame, category, block, index), level in levels.items():
        if frame == poc and category == 2:
            coefficients[block][scan_order[index]] = level
            masks[block] |= 1 << index
    luma = [(int(bool(mask)), mask, *values) for mask, values in zip(masks, coefficients, strict=True)]
    chroma_levels = {key: value for key, value in levels.items() if key[1] != 2}
    return luma + BASE.block_references(chroma_levels, poc, cbp & 0x30)[4:]


def vectors(args, rows, manifest, stock, identity, narrow_proof, *, oracle_log=PROBE_LOG, luma4_weights=None,
            complete_vcl=False):
    levels, pixels = RECT.split.prior.samples(args.oracle_work / oracle_log)
    _, _, matrices, offsets = BASE.trace_sources(args.headers)
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": narrow.picture.NATIVE_AU, "first_mb": START})
    offset = identity["cabac_rbsp_byte_offset"]
    length = (rows[-1]["cabac"]["terminate"][0] + 7) // 8
    cabac = rbsp[offset:offset + length]
    initial = int.from_bytes(cabac[:2], "big") >> 7
    BASE.require(len(cabac) == length and sha256(rbsp).hexdigest() == identity["rbsp_sha256"] and
                 initial == identity["initial_cabac_offset"] and
                 sha256(cabac[:narrow_proof["native_window_bytes"]]).hexdigest() == narrow_proof["native_window_sha256"],
                 "expanded third VCL payload changed the sealed original intra prefix")
    path = args.work / "private-b-intra-span-vectors.txt"
    BASE.require(not complete_vcl or rows[-1]["mb_address"] == identity["last_mb"],
                 "a complete VCL must end at its original last macroblock")
    retired = []
    with path.open("x") as out:
        for index, row in enumerate(rows):
            address = START + index
            end_bin = int(complete_vcl and address == identity["last_mb"])
            BASE.require(row["mb_address"] == address and row["cabac"]["terminate"][3] == end_bin and
                         tuple(pixels[index]["RECON", plane] for plane in range(3)) == stock[index],
                         f"source address, slice continuity, or stock reconstruction changed at MB {address}")
            if address == TARGET:
                retired.append(dict.fromkeys(range(16), INTRA_CELL))
                continue
            geometry, motion, edges = motion_record(row, retired)
            retired.append(edges)
            direct, skipped = bool(row["direct"]), bool(row["skipped"])
            horizontal, vertical, grid = geometry == "16x8", geometry == "8x16", geometry == "8x8"
            mb_type = 0 if direct else {"16x16": 2, "16x8": 6, "8x16": 7, "8x8": 22}[geometry]
            direction = 4 if direct else 5 if grid else 2
            type_commits = 1 if skipped else 2 if direct else 7 if grid or horizontal or vertical else 4
            cbp, transform = row["cbp"], row["transform_8x8"]
            luma4 = bool(not transform and (cbp & 15))
            BASE.require(not luma4 or luma4_weights is not None, f"inter 4x4 luma appears before the sealed boundary at MB {address}")
            steps, commits = row["cabac"], row["mvd_context_updates"]
            left = rows[index - 1] if row["mb_x"] else None
            top = rows[index - COLUMNS] if index >= COLUMNS else None
            near = [item for item in (left, top) if item]
            BASE.require(steps["skip"][4] == 24 + sum(not neighbor["skipped"] for neighbor in near),
                         f"source skip context crossed the native slice boundary at MB {address}")
            lc, tc = (neighbor["cbp"] >> 4 if neighbor else 0 for neighbor in (left, top))
            cbp_context = 81 + (lc == 2) + 2 * (tc == 2) if cbp >> 4 else 77 + (lc != 0) + 2 * (tc != 0)
            prediction = [pixels[index]["PRED", plane] for plane in range(3)]
            BASE.require([sha256(plane).hexdigest() for plane in prediction] == row["prediction_plane_sha256"] and
                         (cbp or tuple(prediction) == stock[index]), f"original prediction reference changed at MB {address}")
            print(narrow.picture.NATIVE_AU, identity["raw_slice_type"], identity["slice_qp_y"], initial, mb_type, direction,
                  *steps.get("type", steps["skip"])[:3], *steps.get("mvd", steps["skip"])[:3], *motion[0][2:],
                  cabac[:8].hex(), b"".join(prediction).hex(), len(commits), file=out)
            for update in commits:
                print(*update, file=out)
            print(length - 8, cbp, transform, row["qp"], row["qp_delta"], *offsets[3], file=out)
            for state in ("cbp", "tx", "qp", "residual", "terminate"):
                print(*steps.get(state, steps.get("cbp", steps["skip"]))[:3], file=out)
            weights = [matrices[3][7], *([luma4_weights] if luma4_weights is not None else []), matrices[3][4], matrices[3][5]]
            print(cabac[8:].hex(), *(matrix.hex() for matrix in weights), b"".join(stock[index]).hex(), file=out)
            blocks = luma4_references(levels[index], RECT.split.POC, cbp) if luma4 else BASE.block_references(levels[index], RECT.split.POC, cbp)
            for block in blocks:
                print(*block, file=out)
            motion += [(0, 0, 0, 0)] * (4 - len(motion))
            print(address, *motion[0][:2], *steps["skip"], cbp_context, type_commits, 1, 1, 1, 1, 1,
                  int(horizontal), *motion[1], int(vertical), int(grid), sum(item["transform_8x8"] for item in near),
                  *motion[2], *motion[3], file=out)
    return path, cabac


def build(args, previous):
    direct = RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.intra_work, args.dispatch_work, args.raster_work, args.grid_work, INTER / "intra_chroma",
              direct.RECON, direct.NEXT, BASE.MVD, BASE.MOTION, BASE.SYNTAX, BASE.SYNTAX / "native_first",
              BASE.SYNTAX / "intra8_two_edges", BASE.AVC, BASE.AVC / "residual", BASE.row.CABAC, RECT.split.prior.QPEL,
              RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in previous["compiled_sources_sha256"].items():
        matching = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(matching, f"sealed B intra input differs: {name}")
        sources[name] = matching[0]
    work = args.work
    driver = sources.pop(f"{TOP}.cpp")
    text = change(driver.read_text(), "constexpr unsigned last_macroblock = 7951;", f"constexpr unsigned last_macroblock = {LAST};")
    text = change(text, "dut.intra_publication_matches() == 32", "dut.intra_publication_matches() == 64")
    (work / driver.name).write_text(text)
    staged = [work / driver.name]
    for name in ("b_intra_case.inc", "b_intra_predict.inc"):
        shutil.copyfile(sources.pop(name), work / name)
    staged.extend(source for source in sources.values() if source.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *staged],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    staged.extend(source for source in sources.values() if source.suffix == ".svh")
    staged.extend(work / name for name in ("b_intra_case.inc", "b_intra_predict.inc"))
    return work / "obj" / f"V{TOP}", {path.name: BASE.digest(path) for path in staged}


def replay(args, executable, vectors, rows, narrow_proof):
    intra = args.intra_work / "private-b-native-intra-vector.txt"
    BASE.require(BASE.digest(intra) == INTRA_VECTOR_SHA256, "sealed original MB7931 replay vector changed")
    observations = []
    for gap, baseline in zip((0, 3), narrow_proof["observations"], strict=True):
        log = args.work / f"gaps-{gap}.log"
        with log.open("x") as output:
            subprocess.run([executable, args.reference, str(gap), intra, vectors], stdout=output,
                           stderr=subprocess.STDOUT, check=True, timeout=480)
        lines = log.read_bytes().splitlines(keepends=True)
        BASE.require(sha256(b"".join(lines[:narrow.COUNT + 1])).hexdigest() == baseline["verilator_log_sha256"],
                     "extended B replay changed the exact sealed 32-macroblock prefix")
        counted = Counter()
        address = START
        for line in lines:
            fields = line.split()
            if fields[0] == b"INTRA":
                expected = baseline["intra"]
                BASE.require(tuple(map(int, fields[1:])) == (TARGET, expected["reconstruction_samples"], expected["coefficient_blocks"],
                                                               expected["causal_west_samples"], expected["pixel_stall_cycles"]),
                             "extended B slice changed MB7931 native intra results")
                address += 1
            elif fields[0] == b"INTRA_EDGES":
                BASE.require(address == TARGET + 1 and tuple(map(int, fields[1:])) == (TARGET, 64),
                             "expanded B intra edge publication differs")
            else:
                au, x, pixels, commits, reads, clamps, tail, *stalls = map(int, fields)
                BASE.require((au, x, pixels, commits) == (narrow.picture.NATIVE_AU, address, 384, len(rows[address - START]["mvd_context_updates"])) and
                             (all(stalls) if gap else not any(stalls)), f"expanded B inter comparison differs at MB {address}")
                counted.update(dict(zip(COUNTERS, (pixels, pixels, reads, clamps, commits, tail), strict=True)))
                address += 1
        BASE.require(address == LAST + 1 and counted["prediction_samples"] == (COUNT - 1) * 384, "B slice stopped before original inter4 boundary")
        observations.append({"gap_cycles": gap, "inter": dict(counted), "intra": baseline["intra"],
                             "intra_west_and_top_readbacks": 64, "total_reconstruction_samples": COUNT * 384,
                             "verilator_log_sha256": BASE.digest(log)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "grid_work", "raster_work", "dispatch_work", "intra_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    source = json.loads((HERE / SOURCE).read_text())
    seal = json.loads(PREFIX.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    original_reference = json.loads(RECT.split.DIRECT.toprow.SEALED.read_text())
    inventory = args.oracle_work / FULL
    BASE.require(BASE.digest(inventory) == source["source_inventory_sha256"] and
                 source["previous_continuous_sha256"] == BASE.digest(CONTINUOUS) and
                 BASE.digest(args.prefix) == json.loads((INTRA / narrow.RECEIPT).read_text())["source_prefix_sha256"] and
                 BASE.digest(manifest_path) == original_reference["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == original_reference["native_reference_i420_sha256"], "expected sealed original B sources")
    identity = narrow.picture.picture_headers(args.headers, args.fixture, manifest)[2]
    rows = json.loads(inventory.read_text())
    stock = stock_span(args.ffmpeg, args.prefix, manifest)
    stimulus, cabac = vectors(args, rows, manifest, stock, identity, seal)
    executable, compiled = build(args, seal)
    observations = replay(args, executable, stimulus, rows, seal)
    output = args.work / "sony-b-intra-span.json"
    output.write_text(json.dumps({"native_au": narrow.picture.NATIVE_AU, "physical_hardware": False, "checkpoint_seeded": False,
                                  "first_mb": START, "last_mb": LAST, "first_coded_inter4_mb": LAST + 1,
                                  "cabac_window_bytes": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
                                  "last_terminate": rows[-1]["cabac"]["terminate"], "intra_address": TARGET,
                                  "intra_west_following_mb": TARGET + 1, "intra_top_following_mb": TARGET + COLUMNS,
                                  "continuous_prefix_sha256": BASE.digest(CONTINUOUS), "source_audit_sha256": BASE.digest(HERE / SOURCE),
                                  "compiled_sources_sha256": compiled, "observations": observations}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
