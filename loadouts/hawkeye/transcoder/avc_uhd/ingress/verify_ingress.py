#!/usr/bin/env python3
"""Verify native AVC Annex B framing and header RTL on the pinned Sony fixture."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import zlib


LEAF = Path(__file__).resolve().parent
TRACE = re.compile(r"\[trace_headers @ [^\]]+\] (.*)")
TRACE_FIELD = re.compile(r"\s*(\d+)\s+(\S+)\s+([01]+)\s+=\s+(-?\d+)$")
NAMED_HEADERS = {"Sequence Parameter Set", "Picture Parameter Set", "Slice Header"}
START = b"\x00\x00\x00\x01"
EPB = re.compile(rb"\x00\x00\x03(?=[\x00-\x03])")
SLICE_NAMES = ("P", "B", "I", "SP", "SI")


def executable(command):
    resolved = shutil.which(command)
    if resolved is None:
        raise ValueError(f"cannot find executable {command}")
    return Path(resolved).absolute()


def pack_header(fields, pps):
    nal_type = fields["nal_unit_type"]
    result = [0, nal_type, fields["nal_ref_idc"]]
    if nal_type == 7:
        result += [fields["profile_idc"], fields["level_idc"], fields["seq_parameter_set_id"],
                   fields["pic_width_in_mbs_minus1"] + 1, fields["pic_height_in_map_units_minus1"] + 1,
                   fields["log2_max_frame_num_minus4"] + 4, fields["log2_max_pic_order_cnt_lsb_minus4"] + 4,
                   fields["max_num_ref_frames"]]
    elif nal_type == 8:
        pps[fields["pic_parameter_set_id"]] = fields
        result += [fields["pic_parameter_set_id"], fields["seq_parameter_set_id"],
                   fields["entropy_coding_mode_flag"], fields.get("transform_8x8_mode_flag", 0),
                   fields.get("pic_scaling_matrix_present_flag", 0), fields["pic_init_qp_minus26"],
                   fields["num_ref_idx_l0_default_active_minus1"], fields["num_ref_idx_l1_default_active_minus1"]]
    else:
        parameter_set = pps[fields["pic_parameter_set_id"]]
        qp_delta = fields["slice_qp_delta"]
        end = fields["last_bit"]
        if end % 8:
            raise ValueError("FFmpeg's CABAC header did not end on a byte boundary")
        result += [fields["first_mb_in_slice"], fields["slice_type"], fields["pic_parameter_set_id"],
                   fields["frame_num"], fields.get("idr_pic_id", 0), fields["pic_order_cnt_lsb"],
                   qp_delta, 26 + parameter_set["pic_init_qp_minus26"] + qp_delta,
                   fields.get("cabac_init_idc", 0), fields.get("disable_deblocking_filter_idc", 0),
                   fields.get("direct_spatial_mv_pred_flag", 0),
                   fields.get("num_ref_idx_l0_active_minus1", parameter_set["num_ref_idx_l0_default_active_minus1"]),
                   fields.get("num_ref_idx_l1_active_minus1", parameter_set["num_ref_idx_l1_default_active_minus1"]),
                   fields.get("no_output_of_prior_pics_flag", 0), fields.get("long_term_reference_flag", 0),
                   fields.get("slice_alpha_c0_offset_div2", 0), fields.get("slice_beta_offset_div2", 0), end // 8 - 1]
    return result


def reference_headers(ffmpeg, media, trace):
    command = [str(ffmpeg), "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info", "-xerror",
               "-f", "h264", "-i", str(media), "-map", "0:v:0", "-c:v", "copy",
               "-bsf:v", "trace_headers", "-f", "null", "-"]
    with trace.open("w") as output:
        subprocess.run(command, stdout=subprocess.DEVNULL, stderr=output, check=True)
    headers = []
    packets = []
    pps = {}
    fields = None
    with trace.open() as log:
        for line in log:
            if not (match := TRACE.search(line)):
                continue
            message = match.group(1).strip()
            if message.startswith("Packet: "):
                if fields is not None:
                    headers.append(pack_header(fields, pps))
                fields = None
                packets.append(int(message.split()[1]))
            elif not packets:
                continue
            elif message in NAMED_HEADERS:
                if fields is not None:
                    headers.append(pack_header(fields, pps))
                fields = {}
            elif fields is not None and (field := TRACE_FIELD.fullmatch(message)):
                fields[field.group(2)] = int(field.group(4))
                fields["last_bit"] = int(field.group(1)) + len(field.group(3))
            elif fields is not None:
                headers.append(pack_header(fields, pps))
                fields = None
    if fields is not None:
        headers.append(pack_header(fields, pps))
    return headers, packets


def reference_rbsp(media, records, slice_offsets):
    expected = []
    cabac = []
    removed = 0
    offset = iter(slice_offsets)
    with media.open("rb") as stream:
        for index, record in enumerate(records):
            size = record["annexb_bytes"]
            if stream.tell() != record["annexb_offset"]:
                raise ValueError(f"unexpected offset at AU {index}")
            packet = stream.read(size)
            if len(packet) != size or sha256(packet).hexdigest() != record["annexb_sha256"]:
                raise ValueError(f"packaged AU {index} differs from its manifest")
            leading, *nals = packet.split(START)
            if leading or not nals or any(not nal for nal in nals):
                raise ValueError(f"unexpected NAL packing at AU {index}")
            for nal in nals:
                payload = nal[1:].rstrip(b"\x00")
                rbsp, escapes = EPB.subn(b"\x00\x00", payload)
                expected.append([index, nal[0], len(rbsp), zlib.crc32(rbsp)])
                removed += escapes
                if (nal[0] & 31) in (1, 5):
                    data = rbsp[next(offset):]
                    initial = (data[0] << 1) | (data[1] >> 7)
                    if initial >= 510:
                        raise ValueError(f"invalid initial CABAC offset in AU {index}")
                    cabac.append([len(data), zlib.crc32(data), initial])
        if stream.read(1):
            raise ValueError("packaged stream has trailing data after the last AU")
    if next(offset, None) is not None:
        raise ValueError("FFmpeg returned more slices than the packaged stream contains")
    return expected, removed, cabac


def build(verilator, output):
    env = os.environ.copy()
    root = verilator.parent.parent / "share/verilator"
    if root.is_dir() and verilator.with_name("verilator_bin").is_file():
        env.update(VERILATOR_ROOT=str(root), VERILATOR_BIN="../../bin/verilator_bin")
    command = [str(verilator), "--cc", "--exe", "--build", "--Wall", "-j", "2",
               "--top-module", "ingress_tb", "--Mdir", str(output / "obj"), "-LDFLAGS", "-lz"]
    sources = ["avc_annexb_rbsp.sv", "avc_header_prefix.sv", "ingress_tb.sv", "ingress_tb.cpp"]
    with (output / "build.log").open("w") as log:
        subprocess.run(command + [str(LEAF / source) for source in sources], env=env, stdout=log,
                       stderr=subprocess.STDOUT, check=True)
    return output / "obj" / "Vingress_tb"


def simulate(binary, media, sizes, output, stem, stalls):
    size_file = output / f"{stem}-sizes.txt"
    size_file.write_text("".join(f"{size}\n" for size in sizes))
    rows = {"F": [], "N": [], "H": [], "D": [], "C": []}
    log = output / f"{stem}.log"
    with log.open("w") as stdout:
        subprocess.run([str(binary), str(media), str(size_file), str(int(stalls))], stdout=stdout, check=True)
    for line in log.read_text().splitlines():
        label, *fields = line.split()
        rows[label].append(list(map(int, fields)))
    return rows


def require_equal(label, actual, expected):
    for index, (observed, reference) in enumerate(zip(actual, expected)):
        if observed != reference:
            raise ValueError(f"{label} {index}: RTL {observed} differs from reference {reference}")
    if len(actual) != len(expected):
        raise ValueError(f"{label}: RTL has {len(actual)} records, reference has {len(expected)}")


def directed_replay(binary, output):
    three_byte_start = b"\x00\x00\x01"
    packets = [
        b"\x00" + START + b"\x09\x12\x00\x00\x03\x01\x13\x00" + three_byte_start + b"\x09\x50\x00\x00",
        three_byte_start + b"\xe7",
        START + b"\x67\x64",
        START + b"\x41\xe0",
        START + b"\x09\x00\x00\x03\x04",
    ]
    media = output / "directed.h264"
    media.write_bytes(b"".join(packets))
    rows = simulate(binary, media, list(map(len, packets)), output, "directed", True)
    require_equal("framing failures", rows["F"], [[1], [4]])
    require_equal("header failures", rows["H"], [[1, 0, 0], [2, 7, 3], [4, 1, 2], [1, 0, 0]])
    require_equal("directed RBSP", rows["N"][:2],
                  [[0, 9, 5, zlib.crc32(b"\x12\x00\x00\x01\x13")], [0, 9, 1, zlib.crc32(b"\x50")]])
    if rows["C"][0][0] != len(packets):
        raise ValueError("directed replay lost an access unit")


def directed_cabac(binary, media, first_au_size, first_slice_offset, output):
    with media.open("rb") as stream:
        nals = stream.read(first_au_size).split(START)[1:]
    parameters = [nal for nal in nals if (nal[0] & 31) in (7, 8)]
    original = next(nal for nal in nals if (nal[0] & 31) == 5)
    cut = first_slice_offset + 8
    while original[cut - 1] == 0:
        cut += 1
    short_nal = original[:cut]
    if len(short_nal) >= 17 or EPB.search(short_nal) or not short_nal[first_slice_offset] & 1:
        raise ValueError("the pinned first IDR no longer fits the directed alignment test")
    bad_alignment = bytearray(short_nal)
    bad_alignment[first_slice_offset] &= 0xFE
    valid = b"".join(START + nal for nal in parameters + [short_nal])
    broken = START + bytes(bad_alignment)
    test_stream = output / "directed-cabac.h264"
    test_stream.write_bytes(valid + broken)
    rows = simulate(binary, test_stream, [len(valid), len(broken)], output, "directed-cabac", True)
    require_equal("short CABAC framing errors", rows["F"], [])
    require_equal("zero alignment bit", [row for row in rows["H"] if row[0] != 0], [[5, 5, 1]])
    data = short_nal[1 + first_slice_offset:]
    require_equal("short CABAC payload wholly within prefix", rows["D"],
                  [[len(data), zlib.crc32(data), (data[0] << 1) | (data[1] >> 7)]])


def main(fixture, output, ffmpeg, verilator):
    manifest = json.loads((fixture / "packet_manifest.json").read_text())
    media = fixture / manifest["payload_filename"]
    records = manifest["packets"]
    output.mkdir(mode=0o700)
    binary = build(verilator, output)
    directed_replay(binary, output)
    headers, reference_sizes = reference_headers(ffmpeg, media, output / "ffmpeg-trace.log")
    slices = [row for row in headers if row[1] in (1, 5)]
    nals, removed, cabac = reference_rbsp(media, records, [row[-1] for row in slices])
    sizes = [record["annexb_bytes"] for record in records]
    require_equal("FFmpeg packet lengths", reference_sizes, sizes)
    directed_cabac(binary, media, sizes[0], slices[0][-1], output)
    rows = simulate(binary, media, sizes, output, "sony", True)
    require_equal("framing failures", rows["F"], [])
    require_equal("NAL type, size and unescaped RBSP CRC32", rows["N"], nals)
    require_equal("FFmpeg syntax fields", rows["H"], headers)
    require_equal("CABAC start and unescaped payload", rows["D"], cabac)
    if rows["C"][0][0] != len(records):
        raise ValueError("Sony replay lost an access unit")
    receipt = {
        "source_sha256": manifest["source_sha256"],
        "access_units": len(sizes),
        "input_bytes": sum(sizes),
        "input_cycles_with_source_header_and_payload_stalls": rows["C"][0][1],
        "nal_counts": dict(sorted(Counter(nal[1] & 31 for nal in nals).items())),
        "rbsp_bytes": sum(nal[2] for nal in nals),
        "emulation_prevention_bytes_removed": removed,
        "ffmpeg_matched_header_records": len(headers),
        "slice_counts": dict(sorted(Counter(SLICE_NAMES[row[4] % 5] for row in slices).items())),
        "verified_cabac_slice_count": len(cabac),
        "verified_cabac_payload_bytes": sum(row[0] for row in cabac),
        "cabac_start_byte_range": [min(row[-1] for row in slices), max(row[-1] for row in slices)],
        "slice_qp_y_range": [min(row[10] for row in slices), max(row[10] for row in slices)],
        "directed_framing_and_syntax_cases": 7,
        "result": "PASS",
    }
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path, help="directory produced by prepare_native_avc.py")
    parser.add_argument("output", type=Path, help="new private directory for build and verification artifacts")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    try:
        main(args.fixture.resolve(), args.output.resolve(), executable(args.ffmpeg), executable(args.verilator))
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
