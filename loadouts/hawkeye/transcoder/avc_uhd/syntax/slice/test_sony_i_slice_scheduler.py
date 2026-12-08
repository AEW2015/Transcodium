#!/usr/bin/env python3
"""Replay Sony's original intra-slice ranges through the raster scheduler."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
TOP = "avc_i_slice_macroblock_scheduler"
WIDTH, HEIGHT = 240, 135
SONY_SHA256 = "9343f4e3b636fe0f972086d8b4d804793d05a231d959b0ad085b1fa8b8c1a298"
SECTION = re.compile(r"^\[trace_headers @ [^]]+\] (Packet: [^\n]+|Sequence Parameter Set|Picture Parameter Set|Slice Header)\n", re.M)
FIELD = re.compile(r"^\[trace_headers @ [^]]+\]\s+\d+\s+(\w+)\s+[01]+\s+=\s+(-?\d+)$", re.M)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def parse_headers(trace, manifest):
    sequence_sets, picture_sets, packets = {}, {}, []
    sections = SECTION.split(trace)
    for kind, body in zip(sections[1::2], sections[2::2], strict=True):
        fields = {name: int(value) for name, value in FIELD.findall(body)}
        if kind.startswith("Packet:"):
            if len(packets) >= len(manifest["packets"]):
                raise ValueError("FFmpeg trace has an unexpected extra packet")
            pts, dts = (int(re.search(rf"\b{key}\s+(-?\d+)", kind)[1]) for key in ("pts", "dts"))
            packet = manifest["packets"][len(packets)]
            if (pts, dts) != (packet["pts"], packet["dts"]):
                raise ValueError("FFmpeg header trace and prepared native packet timestamps differ")
            packets.append([])
        elif kind == "Sequence Parameter Set":
            settings = (fields["pic_width_in_mbs_minus1"], fields["pic_height_in_map_units_minus1"],
                        fields["frame_mbs_only_flag"])
            if settings != (WIDTH - 1, HEIGHT - 1, 1):
                raise ValueError("the original Sony progressive UHD geometry is required")
            sequence_sets[fields["seq_parameter_set_id"]] = settings
        elif kind == "Picture Parameter Set":
            if fields["seq_parameter_set_id"] not in sequence_sets or fields["num_slice_groups_minus1"] != 0 or \
                    fields["entropy_coding_mode_flag"] != 1:
                raise ValueError("expected the source's progressive CABAC PPS with no slice groups")
            settings = (26 + fields["pic_init_qp_minus26"], fields.get("transform_8x8_mode_flag", 0))
            pps_id = fields["pic_parameter_set_id"]
            if picture_sets.setdefault(pps_id, settings) != settings:
                raise ValueError("PPS changed between source packets")
        elif kind == "Slice Header":
            initial_qp, transform8 = picture_sets[fields["pic_parameter_set_id"]]
            packets[-1].append((fields["first_mb_in_slice"], fields["slice_type"] % 5,
                                initial_qp + fields["slice_qp_delta"], transform8))
    if len(packets) != 435 or any(len(packet) != 8 for packet in packets):
        raise ValueError("expected 435 Sony access units with eight slices each")
    return packets


def write_vectors(work, packets):
    vectors = work / "slice-ranges.txt"
    ranges = Counter()
    pictures = 0
    with vectors.open("x") as output:
        for au, packet in enumerate(packets):
            addresses = [slice[0] for slice in packet]
            if addresses != sorted(set(addresses)) or addresses[0] != 0 or addresses[-1] >= WIDTH * HEIGHT:
                raise ValueError(f"invalid original slice start sequence at AU {au}")
            slice_types = {slice[1] for slice in packet}
            if len(slice_types) != 1:
                raise ValueError(f"mixed slice classes at AU {au}")
            if slice_types != {2}:
                continue
            pictures += 1
            ends = addresses[1:] + [WIDTH * HEIGHT]
            for ordinal, ((first, _, qp, transform8), end) in enumerate(zip(packet, ends, strict=True)):
                if not (0 <= qp <= 51 and first < end):
                    raise ValueError(f"invalid I-slice syntax at AU {au}, slice {ordinal}")
                ranges[first, end] += 1
                print(au * 8 + ordinal, first, end, qp, transform8, file=output)
    if pictures != 29:
        raise ValueError("the original Sony fixture has 29 I pictures")
    return vectors, pictures, ranges


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private output directory")
    parser.add_argument("source", type=Path, help="the original Sony A7C MP4")
    parser.add_argument("manifest", type=Path, help="prepared native AVC packet_manifest.json")
    parser.add_argument("trace", type=Path, help="stock FFmpeg trace_headers output for the original file")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    if manifest["source_sha256"] != SONY_SHA256 or digest(args.source) != SONY_SHA256:
        parser.error("expected the hash-verified original Sony camera file")
    packets = parse_headers(args.trace.read_text(), manifest)
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    vectors, pictures, ranges = write_vectors(work, packets)
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    env = runpy.run_path(str(HERE.parents[3] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    sources = [HERE / f"{TOP}.sv", HERE / f"{TOP}_tb.cpp"]
    with (work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "2", "--top-module", TOP,
                        "--Mdir", work / "obj", *sources], env=env(verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    transcript = subprocess.check_output([work / "obj" / f"V{TOP}", vectors], text=True, timeout=60)
    original, directed = transcript.splitlines()
    slices, macroblocks, mb_commands, term_requests, term_ones, internal_term = map(int, original.split())
    faults, midrow = map(int, directed.split())
    arithmetic = HERE.parents[1] / "cabac/avc_cabac_bin_decoder.sv"
    arithmetic_top = "avc_i_slice_terminate_tb"
    arithmetic_sources = [sources[0], arithmetic, HERE / f"{arithmetic_top}.sv"]
    with (work / "terminate-build.log").open("wb") as log:
        subprocess.run([verilator, "--binary", "--timing", "--timescale", "1ns/1ps", "--Wall", "-Wno-PINCONNECTEMPTY",
                        "-j", "2", "--top-module", arithmetic_top, "--Mdir", work / "terminate-obj",
                        f"-I{arithmetic.parent}", *arithmetic_sources], env=env(verilator), stdout=log, stderr=log,
                       check=True, timeout=120)
    synthetic = subprocess.check_output([work / "terminate-obj" / f"V{arithmetic_top}"], text=True, timeout=10)
    if "AVC_SYNTHETIC_TERMINATION_PASS slices=2 zero=1 one=2" not in synthetic:
        raise ValueError("actual CABAC synthetic termination sentinel did not pass")
    report = {"scope": "HawkEye Sony intra-slice scheduler with source headers and modeled termination replies",
              "physical_hardware": False, "source_end_of_slice_bins_decoded": False,
              "source_sha256": SONY_SHA256, "packet_manifest_sha256": digest(args.manifest),
              "ffmpeg_header_trace_sha256": digest(args.trace), "picture_geometry_in_macroblocks": [WIDTH, HEIGHT],
              "original_i_pictures": pictures, "original_i_slices": slices, "matched_raster_macroblocks": macroblocks,
              "modeled_macroblock_cabac_commands_forwarded": mb_commands,
              "modeled_end_of_slice_commands": term_requests, "modeled_end_of_slice_ones": term_ones,
              "modeled_macroblock_owned_mode2_commands": internal_term, "directed_fault_recoveries": faults,
              "directed_non_row_aligned_macroblocks": midrow,
              "synthetic_real_cabac_termination": {"slices": 2, "zero": 1, "one": 2, "source_media": False},
              "original_slice_ranges": [{"start_mb": first, "exclusive_end_mb": end, "slice_count": count}
                                         for (first, end), count in sorted(ranges.items())],
              "compiled_sources_sha256": {path.name: sha256(path.read_bytes()).hexdigest()
                                          for path in (*sources, *arithmetic_sources)}}
    output = work / "sony-i-slice-scheduler.json"
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
