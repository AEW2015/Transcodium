#!/usr/bin/env python3
"""Compare all 240 top-row macroblocks of the first Sony I slice in native RTL."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[1]
sys.path[:0] = [str(HERE.parent / "native_pair"), str(AVC / "reference")]
import sony_pair_reference as coefficient_reference
from test_sony_native_pair import Cabac, compare_ffmpeg, residual, syntax
from test_sony_native_first_mb import (CABAC, REFERENCE, SONY_SHA256, TABLE, digest, original_nal,
                                       pack, require, source_syntax, source_tables)
from scaling.verify_scaling_lists import expected_from_trace
from test_original_i16_chroma import pps_offsets
from test_original_i8_macroblock import source_weights
from verify_sony_first_i_picture import command, decode

from sony_pair_reference import SOURCE_ARCHIVE_SHA256, TRACE_ROW, replace


PIXEL_TOP = "sony_native_pair_pixels_tb"
ROW_TOP = "sony_native_row_pixels_tb"
MB_COLUMNS = 240
WIDTH, HEIGHT = 3840, 2160
ACTUAL_SLICE_END = 3839
PAIR_PIXELS = HERE.parent / "native_pair/pixels/sony-native-pair-pixels.json"
PICTURE_REFERENCE = AVC / "reference/sony-first-i-picture.json"
END_MARKER = re.compile(r"\[h264 @ (\S+)\] HAWKEYE_FIRST_SLICE_END (\d+)\n")


def read_access_unit(fixture, manifest):
    packet = manifest["packets"][0]
    with (fixture / manifest["payload_filename"]).open("rb") as payload:
        payload.seek(packet["annexb_offset"])
        access_unit = payload.read(packet["annexb_bytes"])
    require(sha256(access_unit).hexdigest() == packet["annexb_sha256"], "original first access unit differs")
    return access_unit


def probe_row(archive, work, jobs, access_unit):
    # Use the exact coefficient tap from the preceding gate with a row-sized trace window.
    coefficient_reference.CABAC_HELPERS = replace(
        coefficient_reference.CABAC_HELPERS, "relative >= 0 && relative < 2",
        f"sl->resync_mb_x == 0 && sl->resync_mb_y == 0 && relative >= 0 && relative < {MB_COLUMNS}")
    coefficient_reference.END_TAP = replace(
        coefficient_reference.END_TAP, "if (current >= first && current < first + 2)",
        f"if (first == 0 && eos) av_log(h->avctx, AV_LOG_INFO, \"HAWKEYE_FIRST_SLICE_END %d\\n\", current);\n"
        f"                if (first == 0 && current >= 0 && current < {MB_COLUMNS})")
    ffmpeg, hashes = coefficient_reference.build(archive, work, jobs)
    trace_path = work / "ffmpeg-row.log"
    command([ffmpeg, "-hide_banner", "-nostdin", "-v", "info", "-xerror", "-threads", "1", "-f", "h264",
             "-i", access_unit, "-map", "0:v:0", "-frames:v", "1", "-f", "null", "-"], work, trace_path)
    transcript = trace_path.read_text()
    groups = defaultdict(list)
    for instance, kind, values in TRACE_ROW.findall(transcript):
        groups[instance].append((kind, tuple(map(int, values.split()))))
    require(groups and all(rows == next(iter(groups.values())) for rows in groups.values()),
            "FFmpeg decoder instances did not agree on the source first-row entropy")
    ones = Counter((instance, int(address)) for instance, address in END_MARKER.findall(transcript))
    require(ones == Counter((instance, ACTUAL_SLICE_END) for instance in groups),
            "expected a real asserted terminate bin at the native end of the first slice")
    headers, levels, flags = {}, defaultdict(dict), {}
    for kind, values in next(iter(groups.values())):
        if kind == "HEADER":
            address, *fields = values
            require(address not in headers, "duplicate stock header")
            headers[address] = fields
        elif kind == "LEVEL":
            address, category, block, scan, value = values
            key = category, block, scan
            require(key not in levels[address], "duplicate stock signed level")
            levels[address][key] = value
        else:
            first, address, value = values
            require(first == 0 and address not in flags and value == 0, "first-row terminate evidence differs")
            flags[address] = value
    require(set(headers) == set(flags) == set(range(MB_COLUMNS)) and set(levels) <= set(headers),
            "incomplete stock macroblock row")
    result = [{"header": headers[addr], "end": flags[addr],
               "levels": [[*key, value] for key, value in sorted(levels[addr].items())]}
              for addr in range(MB_COLUMNS)]
    digest_path = work / "ffmpeg-row-normalized.json"
    digest_path.write_text(json.dumps(result, separators=(",", ":")) + "\n")
    return result, digest(digest_path), hashes


def picture_pixels(path):
    image = path.read_bytes()
    y_base = 0
    cb_base = WIDTH * HEIGHT
    cr_base = cb_base + (WIDTH // 2) * (HEIGHT // 2)
    return [bytes(image[y_base + y * WIDTH + 16 * mb + x] for y in range(16) for x in range(16)) +
            bytes(image[base + y * (WIDTH // 2) + 8 * mb + x]
                  for base in (cb_base, cr_base) for y in range(8) for x in range(8))
            for mb in range(MB_COLUMNS)]


def create_vectors(args, work, manifest, stock, row_pixels):
    source_syntax(args)
    row = json.loads(args.seams.read_text())[0]
    fields = args.syntax.read_text().splitlines()[0].split()
    require((row["au"], row["first_mb"]) == (0, 0), "expected the original first I slice")
    cabac_start, prefix_size = int(fields[10]), len(bytes.fromhex(fields[11]))
    rbsp = original_nal(args.fixture, manifest, row)
    require(rbsp.startswith(bytes.fromhex(fields[11])), "source first-slice header prefix differs")
    reference_tables, tables_sha = source_tables(work / "src")
    rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", TABLE.read_text())]
    arithmetic = runpy.run_path(str(REFERENCE))
    decoder = Cabac(rbsp[cabac_start:], row["slice_qpy"], rom, arithmetic)
    require(decoder.initial == int(fields[3]), "first-slice CABAC seed differs")
    addresses, matrices = source_weights(args.headers)
    pps = addresses[0, 0]
    luma4 = sorted((pos, weight) for category, _, pos, weight in expected_from_trace(args.headers)[pps][2]
                   if category == 0)
    require([pos for pos, _ in luma4] == list(range(16)), "missing native 4x4 scaling list")
    matrix_args = [pack([weight for _, weight in luma4], 8)]
    matrix_args += [pack(matrices[pps, index], 8) for index in (6, 1, 2)]
    path = work / "private-row-vectors.txt"
    cases, combinations = Counter(), Counter()
    expected_i420 = sha256()
    left = None
    with path.open("x") as stream:
        print(0, 0, row["slice_qpy"], decoder.initial, prefix_size, cabac_start, *pps_offsets(args.headers)[pps],
              *matrix_args, rbsp.hex(), file=stream)
        for address, (observed, patch) in enumerate(zip(stock, row_pixels, strict=True)):
            header = syntax(decoder, left)
            if address == 0:
                require(header["cabac"] == (row["cabac_bits_consumed"], row["cod_range"], row["cod_offset"]),
                        "first macroblock differs from verified source syntax")
            blocks, header["coded"] = residual(decoder, header, left, reference_tables)
            end = decoder.terminate()
            compare_ffmpeg(header, blocks, end, observed, (0, address))
            transform = "intra8" if header["tx8"] else "intra16"
            cases[transform] += 1
            cases["coefficient_blocks"] += len(blocks)
            cases["nonzero_coefficients"] += sum(record[3].bit_count() for record in blocks)
            if left:
                prev = "intra8" if left["tx8"] else "intra16"
                combinations[f"{prev}_to_{transform}"] += 1
            print(header["tx8"], *decoder.position(), patch.hex(), file=stream)
            expected_i420.update(patch)
            left = header
    bits, dec_range, offset = decoder.position()
    return path, {"rbsp_sha256": sha256(rbsp).hexdigest(), "rbsp_bytes_fed": len(rbsp),
                  "stock_and_rtl_row_i420_mb_order_sha256": expected_i420.hexdigest(),
                  "transform_counts": {name: cases[name] for name in ("intra16", "intra8")},
                  "transform_transitions": dict(sorted(combinations.items())),
                  "coefficient_blocks_checked_by_software_oracles": cases["coefficient_blocks"],
                  "nonzero_levels_checked_by_software_oracles": cases["nonzero_coefficients"],
                  "actual_consumed_cabac_bits": bits, "diagnostic_bit_counter_wraps": bits // 65536,
                  "row_terminal_range": dec_range,
                  "row_terminal_offset": offset, "ffmpeg_table_sources_sha256": tables_sha}


def stage_row_harness(work):
    receipt = json.loads(PAIR_PIXELS.read_text())
    expected = receipt["compiled_sources_sha256"]
    by_name = {path.name: path for path in AVC.glob("**/*") if path.is_file()}
    compiled = []
    for name, expected_hash in expected.items():
        path = by_name[name]
        require(digest(path) == expected_hash, f"exact pair source differs: {name}")
        if path.stem != PIXEL_TOP:
            compiled.append(path)
    sv = by_name[f"{PIXEL_TOP}.sv"].read_text()
    sv = replace(sv, f"module {PIXEL_TOP} (", f"module {ROW_TOP} (")
    sv = replace(sv, ".MAX_MACROBLOCKS(2)", f".MAX_MACROBLOCKS({MB_COLUMNS})")
    sv_path = work / f"{ROW_TOP}.sv"
    sv_path.write_text(sv)

    cpp = by_name[f"{PIXEL_TOP}.cpp"].read_text()
    cpp = replace(cpp, f"V{PIXEL_TOP}", f"V{ROW_TOP}", count=2)
    cpp = replace(cpp, "std::array<Expected, 2>", f"std::array<Expected, {MB_COLUMNS}>")
    cpp = replace(cpp, "        bool initialized = false;",
                  "        bool initialized = false;\n        unsigned bits_seen = 0, previous_bits = 0;")
    cpp = replace(cpp, "            if (!initialized && dut.bits_read == 9) {",
                  "            const unsigned new_bits = dut.bits_read;\n"
                  "            const unsigned delta = (new_bits - previous_bits) & 65535;\n"
                  "            require(delta <= 1, \"CABAC bit counter reseeded or skipped a bit\");\n"
                  "            bits_seen += delta;\n            previous_bits = new_bits;\n"
                  "            if (!initialized && bits_seen == 9) {")
    cpp = replace(cpp, "dut.bits_read == expected.bits", "bits_seen == expected.bits")
    cpp = replace(cpp, "cycle < 30'000 + source.rbsp.size() * (gap + 1)",
                  "cycle < 3'000'000 + source.rbsp.size() * (gap + 1)")
    cpp = replace(cpp, "output_mb == 2 && retired == 2", "output_mb == source.macroblocks.size() && "
                  "retired == source.macroblocks.size()")
    cpp = replace(cpp, "pairs * 2 << ' ' << pairs * 768", f"pairs * {MB_COLUMNS} << ' ' << pairs * {MB_COLUMNS*384}")
    cpp_path = work / f"{ROW_TOP}.cpp"
    cpp_path.write_text(cpp)
    return [*compiled, sv_path, cpp_path]


def build_rtl(work, verilator):
    env = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    sources = stage_row_harness(work)
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\n'
                    'lint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/avc_uhd_i_pair_reconstruct.sv"\n')
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "2",
                        "--Mdir", work / "obj", "--top-module", ROW_TOP, f"-I{CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    return work / "obj" / f"V{ROW_TOP}", {path.name: digest(path) for path in sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private scratch directory")
    parser.add_argument("clip", type=Path, help="unmodified Sony MP4")
    parser.add_argument("fixture", type=Path, help="verified native Annex B fixture")
    parser.add_argument("headers", type=Path, help="original Sony FFmpeg trace_headers log")
    parser.add_argument("seams", type=Path, help="verified original-i-residual-seams.json")
    parser.add_argument("syntax", type=Path, help="verified original-i-slices.txt")
    parser.add_argument("archive", type=Path, help="pinned FFmpeg 8.0 release archive")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    first = json.loads(PICTURE_REFERENCE.read_text())
    require(manifest["source_sha256"] == SONY_SHA256 == digest(args.clip), "expected the original Sony recording")
    require(manifest["packets"][0]["pts"] == first["native_pts"] and digest(manifest_path) == first["packet_manifest_sha256"],
            "expected the pinned original first-picture native manifest")
    source = work / "au0-native.h264"
    source.write_bytes(read_access_unit(args.fixture, manifest))
    ffmpeg = Path(shutil.which(args.ffmpeg) or args.ffmpeg).resolve()
    require(digest(ffmpeg) == first["stock_ffmpeg_sha256"], "expected the previously verified stock FFmpeg binary")
    frame = work / "stock.i420"
    frame_hash = decode(ffmpeg, source, frame, work, work / "stock.log")
    require(frame_hash == first["stock_and_instrumented_i420_sha256"], "decoded first I picture differs from pinned source")
    stock, stock_digest, probe_hashes = probe_row(args.archive, work, args.jobs, source)
    path, native = create_vectors(args, work, manifest, stock, picture_pixels(frame))
    executable, hashes = build_rtl(work, Path(shutil.which(args.verilator) or args.verilator).absolute())
    repeat = []
    for gap in (0, 3):
        line = subprocess.check_output([executable, path, str(gap)], text=True, timeout=90)
        (work / f"gaps-{gap}.log").write_text(line)
        runs, macroblocks, samples, minimum, maximum = map(int, line.split())
        require((runs, macroblocks, samples) == (1, MB_COLUMNS, MB_COLUMNS * 384) and minimum == maximum,
                "expected one full original top row")
        repeat.append({"gap_cycles": gap, "matched_macroblocks": macroblocks, "matched_i420_samples": samples,
                       "actual_zero_terminate_bins": macroblocks, "model_cycles_through_last_pixels": maximum})
    receipt = {
        "scope": "One continuous native Sony Au 0 first-slice row from CABAC start through 240 macroblocks and left pixels",
        "physical_hardware": False, "single_native_cabac_init": True,
        "native_access_unit": 0, "native_pts": first["native_pts"], "macroblock_row": 0,
        "rtl_last_mb": MB_COLUMNS - 1, "actual_first_slice_end_mb_observed_by_software": ACTUAL_SLICE_END,
        "source_sha256": SONY_SHA256, "packet_manifest_sha256": digest(manifest_path),
        "stock_ffmpeg_sha256": digest(ffmpeg),
        "stock_pinned_full_i_picture_sha256": frame_hash, "pair_pixel_receipt_sha256": digest(PAIR_PIXELS),
        "ffmpeg_source_archive_sha256": SOURCE_ARCHIVE_SHA256, "ffmpeg_probe_sources_sha256": probe_hashes,
        "stock_normalized_entropy_sha256": stock_digest, **native,
        "compiled_sources_sha256": hashes, "observations": repeat,
    }
    destination = work / "sony-native-first-row.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
