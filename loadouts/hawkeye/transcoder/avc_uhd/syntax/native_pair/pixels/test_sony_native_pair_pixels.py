#!/usr/bin/env python3
"""Check both original macroblocks against stock FFmpeg's full Y, Cb, and Cr samples."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
sys.path.insert(0, str(AVC / "syntax/native_first"))
from test_sony_native_first_mb import CABAC, SONY_SHA256, digest, original_nal, pack, require
from scaling.verify_scaling_lists import expected_from_trace
from test_i16_first_luma import HEIGHT, WIDTH, software_frame_strips
from test_original_i16_chroma import pps_offsets
from test_original_i8_macroblock import source_weights


TOP = "sony_native_pair_pixels_tb"
PAIR_ENTROPY = HERE.parent / "sony-native-pair.json"
SINGLE_ENTROPY = AVC / "syntax/native_first/sony-native-first-mb.json"


def unpack_vector(stream):
    line = stream.readline()
    while line:
        columns = line.split()
        require(len(columns) == 20, "invalid original entropy pair vector header")
        macroblocks = []
        header = columns[6:-1]
        for index in range(2):
            if index:
                header = stream.readline().split()
            require(len(header) == 13, "invalid private macroblock metadata")
            for _ in range(int(header[0])):
                require(len(stream.readline().split()) == 6, "invalid private coefficient boundary data")
            end, *state = map(int, stream.readline().split())
            require(end == 0 and len(state) == 3, "expected the actual zero terminate bin")
            macroblocks.append((int(header[2]), state))
        yield list(map(int, columns[:6])), bytes.fromhex(columns[-1]), macroblocks
        line = stream.readline()


def stock_macroblock(strip, ordinal, mb_y):
    result = bytes(strip[(16 * mb_y + y) * 32 + 16 * ordinal + x]
                   for y in range(16) for x in range(16))
    for plane in (0, 1):
        base = 32 * HEIGHT + plane * 8 * HEIGHT
        result += bytes(strip[base + (8 * mb_y + y) * 16 + 8 * ordinal + x]
                        for y in range(8) for x in range(8))
    return result


def vectors(args, work, manifest, checked_entropy):
    addresses, matrices = source_weights(args.headers)
    for pps, (_, _, entries) in expected_from_trace(args.headers).items():
        ordered = sorted((pos, weight) for category, _, pos, weight in entries if category == 0)
        require([position for position, _ in ordered] == list(range(16)), "missing 4x4 luma scaling list")
        matrices[pps, 0] = [weight for _, weight in ordered]
    offsets = pps_offsets(args.headers)
    stock = software_frame_strips(args.clip, args.ffmpeg, work / "stock.log", width=32)
    samples = sha256()
    original = sha256()
    path = work / "private-pairs.txt"
    count = 0
    total_bits = [0, 0]
    with args.entropy_vectors.open() as prepared, path.open("x") as out:
        for (au, address, qp, start, prefix, initial), rbsp, macroblocks in unpack_vector(prepared):
            identity = {"au": au, "first_mb": address}
            require(rbsp == original_nal(args.fixture, manifest, identity), "expected the original verified slice RBSP")
            require(address % (WIDTH // 16) == 0, "native slice must begin at the picture's left edge")
            original.update(rbsp)
            pps = addresses[au, address]
            weights = [pack(matrices[pps, category], 8) for category in (0, 6, 1, 2)]
            print(au, address, qp, initial, prefix, start, *offsets[pps], *weights, rbsp.hex(), file=out)
            strip = stock[manifest["packets"][au]["pts"]]
            for ordinal, (transform, state) in enumerate(macroblocks):
                patch = stock_macroblock(strip, ordinal, address // (WIDTH // 16))
                print(transform, *state, patch.hex(), file=out)
                samples.update(patch)
                total_bits[ordinal] += state[0]
            count += 1
    single = json.loads(SINGLE_ENTROPY.read_text())
    require([count, *total_bits] == [232, single["through_terminate_bits"], checked_entropy["paired_cabac_bits"]],
            "source pair input/checkpoints differ from the sealed entropy runs")
    require(original.hexdigest() == single["source_slice_rbsp_sha256"], "source slice coverage digest differs")
    return path, samples.hexdigest(), original.hexdigest()


def build(work, verilator, checked_entropy):
    env = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    candidates = {path.name: path for path in AVC.glob("**/*.sv")}
    sources = [candidates[name] for name, sha in checked_entropy["compiled_sources_sha256"].items()
               if name.endswith(".sv") and digest(candidates[name]) == sha]
    require(len(sources) == len(checked_entropy["compiled_sources_sha256"]) - 1, "native entropy RTL differs")
    sources += [candidates[name] for name in ("avc_uhd_inverse_scale.sv", "avc_uhd_reconstruct_block.sv",
                                              "avc_uhd_dc_transform.sv", "avc_uhd_intra8_predict.sv",
                                              "avc_uhd_intra8_reconstruct.sv", "avc_uhd_i16_luma_reconstruct.sv",
                                              "avc_uhd_i16_chroma_reconstruct.sv", "avc_uhd_intra8_left_luma.sv",
                                              "avc_uhd_i_pair_reconstruct.sv", f"{TOP}.sv")]
    sources.append(HERE / f"{TOP}.cpp")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\n'
                    'lint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n'
                    'lint_off -rule UNUSEDSIGNAL -file "*/avc_uhd_i_pair_reconstruct.sv"\n')
    with (work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "2",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{CABAC}", lint, *sources], env=env(verilator),
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    return work / "obj" / f"V{TOP}", {path.name: digest(path) for path in sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private scratch directory")
    parser.add_argument("clip", type=Path, help="unmodified Sony MP4")
    parser.add_argument("fixture", type=Path, help="verified native Annex B fixture")
    parser.add_argument("headers", type=Path, help="original Sony FFmpeg trace_headers log")
    parser.add_argument("entropy_vectors", type=Path, help="private-native-pairs.txt from the sealed native pair replay")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    require(manifest["source_sha256"] == SONY_SHA256 == digest(args.clip), "expected original Sony camera MP4")
    entropy = json.loads(PAIR_ENTROPY.read_text())
    private, pixel_digest, rbsp_digest = vectors(args, work, manifest, entropy)
    executable, compiled = build(work, Path(shutil.which(args.verilator) or args.verilator).absolute(), entropy)
    observations = []
    for gaps in (0, 3):
        text = subprocess.check_output([executable, private, str(gaps)], text=True, timeout=180)
        (work / f"gaps-{gaps}.log").write_text(text)
        pairs, macroblocks, matched, minimum, maximum = map(int, text.split())
        require((pairs, macroblocks, matched) == (232, 464, 178176), "incomplete matched native 4:2:0 output")
        observations.append({"gap_cycles": gaps, "pairs": pairs, "macroblocks": macroblocks, "i420_samples": matched,
                             "luma_samples": macroblocks * 256, "cb_samples": macroblocks * 64,
                             "cr_samples": macroblocks * 64, "minimum_cycles_through_pair_pixels": minimum,
                             "maximum_cycles_through_pair_pixels": maximum})
    receipt = {"scope": "Native first and second Sony I-slice macroblocks reconstructed in RTL with accepted left pixels",
               "single_native_cabac_init_per_slice": True, "physical_hardware": False, "source_sha256": SONY_SHA256,
               "manifest_sha256": digest(manifest_path), "trace_headers_sha256": digest(args.headers),
               "entropy_receipt_sha256": digest(PAIR_ENTROPY), "source_slice_rbsp_sha256": rbsp_digest,
               "stock_ffmpeg_sha256": digest(Path(shutil.which(args.ffmpeg) or args.ffmpeg)),
               "stock_and_rtl_i420_pairs_sha256": pixel_digest, "compiled_sources_sha256": compiled,
               "observations": observations}
    destination = work / "sony-native-pair-pixels.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
