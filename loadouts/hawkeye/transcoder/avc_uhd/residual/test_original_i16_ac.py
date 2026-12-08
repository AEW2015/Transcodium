#!/usr/bin/env python3
"""Replay the first Sony Intra16 luma AC residual block after verified DC."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess

from test_original_i16_dc import CABAC, EXPECTED as DC_EXPECTED, HERE, SONY_SHA256, build, digest, load_rows, require


EXPECTED = HERE / "original-i16-ac.json"
TABLE = CABAC / "avc_cabac_context_420_table.svh"
REFERENCE = CABAC / "test_cabac.py"
EPB = re.compile(rb"\x00\x00\x03(?=[\x00-\x03])")


def extend_tail(row, fixture, manifest, span=64):
    record = manifest["packets"][row["au"]]
    with (fixture / manifest["payload_filename"]).open("rb") as media:
        media.seek(record["annexb_offset"])
        packet = media.read(record["annexb_bytes"])
    require(sha256(packet).hexdigest() == record["annexb_sha256"], "inconsistent source access unit")
    prefix = bytes.fromhex(row["tail_hex"])
    matches = []
    for nal in packet.split(b"\x00\x00\x00\x01")[1:]:
        if nal and (nal[0] & 31) in (1, 5):
            rbsp = EPB.sub(b"\x00\x00", nal[1:max(129, 2 * (span + 64))])
            header_window = rbsp[:128]
            start = header_window.find(prefix)
            if start >= 0:
                require(header_window.find(prefix, start + 1) < 0, "ambiguous source continuation within a slice")
                matches.append(rbsp[start:start + span].hex())
    require(len(matches) == 1, "the checked post-QP prefix must identify one source slice")
    return {**row, "tail_hex": matches[0]}


def reference_decoder(row, tuples, arithmetic, post_qp=False):
    trace = arithmetic["Trace"]()
    trace.active = True
    trace.range = row["cod_range" if post_qp else "levels_cod_range"]
    trace.offset = row["cod_offset" if post_qp else "levels_cod_offset"]
    first_bit = row["tail_first_bit"] + (0 if post_qp else row["levels_bits"])
    source_bits = ''.join(f'{value:08b}' for value in bytes.fromhex(row["tail_hex"]))
    bits = iter(map(int, source_bits[first_bit:]))

    contexts = {}

    def decode(context):
        if context not in contexts:
            defined, m, n = tuples[context] >> 16, (tuples[context] >> 8) & 255, tuples[context] & 255
            require(defined == 1, f"missing I-slice coefficient for context {context}")
            m = m - 256 if m & 128 else m
            n = n - 256 if n & 128 else n
            pre = min(126, max(1, ((m * row["slice_qpy"]) >> 4) + n))
            contexts[context] = (63 - pre, 0) if pre < 64 else (pre - 64, 1)
        value, state, mps = trace.bin(arithmetic["DECISION"], *contexts[context], bits=bits)
        contexts[context] = (state, mps)
        return value

    def bypass():
        return trace.bin(arithmetic["BYPASS"], bits=bits)[0]

    return first_bit, trace, decode, bypass


def decode_ac(trace, decode, bypass, cbf_context, syntax=(120, 181, 237, 15)):
    significant_base, last_base, level_base, length = syntax
    coded = decode(cbf_context)
    mask, last = 0, 0
    if coded:
        for sn in range(length - 1):
            if decode(significant_base + sn):
                mask |= 1 << sn
                if decode(last_base + sn):
                    last = sn
                    break
        else:
            last = length - 1
            mask |= 1 << last
    map_state = len(trace.bits), trace.range, trace.offset

    levels = [0] * 16
    eq1 = gt1 = 0
    for sn in range(last, -1, -1):
        if not (mask >> sn) & 1:
            continue
        magnitude = 1 + decode(level_base if gt1 else level_base + min(eq1 + 1, 4))
        if magnitude > 1:
            continuation = level_base + 5 + min(gt1, 4)
            while magnitude < 15 and decode(continuation):
                magnitude += 1
            if magnitude == 15:
                order = 0
                while bypass():
                    order += 1
                suffix = sum(bypass() << place for place in reversed(range(order)))
                magnitude = 14 + (1 << order) + suffix
        levels[sn] = -magnitude if bypass() else magnitude
        eq1 += magnitude == 1
        gt1 += magnitude > 1
    return coded, mask, last, map_state, (len(trace.bits), trace.range, trace.offset), levels


def block_reference(row, tuples, arithmetic):
    first_bit, trace, decode, bypass = reference_decoder(row, tuples, arithmetic)
    # Both neighbors of the first 4x4 block at the slice start are unavailable.
    return first_bit, *decode_ac(trace, decode, bypass, 92)


def run(work, verilator, seams, dc_oracle, fixture):
    checked_dc = json.loads(DC_EXPECTED.read_text())
    require(digest(seams) == checked_dc["original_seams_sha256"] and
            digest(dc_oracle) == checked_dc["independent_oracle_sha256"], "the original post-DC fixture differs")
    work.mkdir(mode=0o700, parents=True)
    rows = load_rows(seams, dc_oracle)
    manifest_file = fixture / "packet_manifest.json"
    manifest = json.loads(manifest_file.read_text())
    require(manifest["source_sha256"] == SONY_SHA256, "fixture source is not the original Sony clip")
    tuples = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", TABLE.read_text())]
    arithmetic = runpy.run_path(str(REFERENCE))
    expected = []
    extended = 0
    private = work / "private-vectors.txt"
    with private.open("x") as vectors:
        for idx, row in enumerate(rows):
            require(row["cbp_luma"] == 15 and row["first_mb"] % 240 == 0,
                    "the first luma block requires AC coding at a UHD slice row start")
            try:
                first_bit, coded, mask, last, map_state, level_state, levels = block_reference(row, tuples, arithmetic)
            except StopIteration:
                row = extend_tail(row, fixture, manifest)
                first_bit, coded, mask, last, map_state, level_state, levels = block_reference(row, tuples, arithmetic)
                extended += 1
            expected.append((coded, mask, map_state[0], level_state[0], levels))
            fields = [idx, row["levels_cod_range"], row["levels_cod_offset"], row["slice_qpy"], first_bit,
                      coded, mask, last, *map_state, *level_state, *levels, row["tail_hex"]]
            print(*fields, file=vectors)
    executable, compiled = build(work, verilator, ac=True)
    observations = []
    map_bits = sum(item[2] for item in expected)
    bits = sum(item[3] for item in expected)
    coded = sum(item[0] for item in expected)
    entries = sum(item[1].bit_count() for item in expected)
    normalized = work / "normalized-levels.json"
    for stalls in (0, 3):
        transcript = subprocess.check_output([executable, private, str(stalls), "--ac"], text=True, timeout=60)
        (work / f"stalls-{stalls}.log").write_text(transcript)
        *values, terminal = transcript.splitlines()
        require(terminal == f"AVC_ORIGINAL_I16_AC_PASS blocks=143 coefficients={entries} tail_bits={bits} stalls={stalls}" and
                len(values) == len(expected),
                "the RTL did not complete all original first AC block comparisons")
        reproduced = []
        for idx, (line, item, row) in enumerate(zip(values, expected, rows, strict=True)):
            label, ordinal, *coefficients = line.split()
            observed = list(map(int, coefficients))
            require(label == "L" and int(ordinal) == idx and observed == item[4],
                    f"signed AC coefficients differ at block {idx}")
            reproduced.append({"au": row["au"], "first_mb": row["first_mb"], "mb_qpy": row["mb_qpy"],
                               "levels_ac_scan": observed[:15]})
        if stalls == 0:
            normalized.write_text(json.dumps({"blocks": reproduced}, indent=2) + "\n")
        else:
            require(json.loads(normalized.read_text())["blocks"] == reproduced, "stalls changed the signed AC results")
        observations.append({"first_i16_luma_ac_blocks": len(rows), "coded_blocks": coded,
                             "distinct_significance_maps": len({item[1] for item in expected}),
                             "signed_coefficients": entries, "map_source_bits": map_bits, "source_bits_consumed": bits,
                             "source_and_result_stalls": stalls})
    return {"scope": "Sony first I16 luma AC block map and signed levels through RTL CABAC from verified post-DC seeds",
            "physical_hardware": False, "arithmetic_seeded_at_post_dc": True,
            "post_qp_seams_sha256": digest(seams), "post_dc_seed_oracle_sha256": digest(dc_oracle),
            "prepared_annexb_manifest_sha256": digest(manifest_file), "extended_source_windows": extended,
            "normalized_levels_sha256": digest(normalized),
            "reference_arithmetic_sha256": digest(REFERENCE), "compiled_sources_sha256": compiled,
            "observations": observations}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private scratch directory")
    parser.add_argument("seams", type=Path, help="the DC replay's original Sony post-QP seams")
    parser.add_argument("dc_oracle", type=Path, help="the DC replay's original post-DC oracle")
    parser.add_argument("fixture", type=Path, help="original Sony Annex B fixture from prepare_native_avc.py")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    report = run(args.work.resolve(), tool, args.seams, args.dc_oracle, args.fixture)
    (args.work / EXPECTED.name).write_text(json.dumps(report, indent=2) + "\n")
    require(report == json.loads(EXPECTED.read_text()), "the AC replay differs from the checked receipt")
    print(args.work / EXPECTED.name)
