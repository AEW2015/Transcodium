#!/usr/bin/env python3
"""Bind native AU4/AU5 CABAC and actual L0/L1 use to the original AU0/AU3 surfaces."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
AU2_PICTURE = HERE.parent / "b_au2_picture"
sys.path.insert(0, str(AU2_PICTURE))
import probe_sony_b_au2_picture as au2
from audit_sony_b_au2 import digest, require, first_rtl
from test_reference_pictures import Vectors, default_heads, field, sony_pictures, stock_sets


SOURCE = AU2_PICTURE / au2.REPORT
I_PROOF = HERE.parents[2] / "syntax/native_picture/sony-native-i-picture.json"
P_PROOF = HERE.parent / "p_same_instance_picture/sony-p-same-instance-gap-0.json"
AUS = (4, 5)
REFERENCE_TAG = re.compile(r"\bHAWKEYE_B_(NEXT_MB|NEXT_GRID|SLICE_SUB|PICTURE_END) (\d+) ([^\n]+)")
CABAC_TAG = re.compile(r"\bHAWKEYE_NEXT_CABAC (\d+) (\d+) (\w+) ([^\n]+)")
NATIVE_POC = {1: 4, 2: 5}


def instrument(source, pinned):
    hashes = {}
    for filename, expected in pinned.items():
        path = source / "libavcodec" / filename
        text = path.read_text()
        require(digest(path) == expected, f"sealed AU2 source tap differs in {filename}")
        if filename in ("h264_slice.c", "h264_cabac.c"):
            pattern = "sl->slice_type_nos == AV_PICTURE_TYPE_B && sl->poc_lsb == 31"
            require(pattern in text, f"sealed B probe POC selector differs in {filename}")
            text = text.replace(pattern, "sl->slice_type_nos == AV_PICTURE_TYPE_B && (sl->poc_lsb == 1 || sl->poc_lsb == 2)")
        if filename == "h264_slice.c":
            for tag in ("B_NEXT_MB", "B_NEXT_GRID", "B_SLICE_SUB", "B_PICTURE_END"):
                pattern = rf'("HAWKEYE_{tag} )([^"\n]+",\n\s*)'
                text, count = re.subn(pattern, r"\g<1>%d \g<2>sl->poc_lsb, ", text)
                require(count == 1, f"missing AU4/AU5 source POC tag for {tag}")
        path.write_text(text)
        hashes[filename] = digest(path)
    return hashes


def native_prefix(fixture, inventory, target, previous_hash):
    statuses = []
    with (fixture / inventory["payload_filename"]).open("rb") as stream, target.open("xb") as output:
        earlier = sha256()
        for au, packet in enumerate(inventory["packets"][:6]):
            require(stream.tell() == packet["annexb_offset"], "native prefix access-unit boundary differs")
            data = stream.read(packet["annexb_bytes"])
            checksum = sha256(data).hexdigest()
            require(len(data) == packet["annexb_bytes"] and checksum == packet["annexb_sha256"], f"original AU{au} packet bytes changed")
            if au < 4:
                earlier.update(data)
            output.write(data)
            statuses.append({"native_au": au, "annexb_bytes": len(data), "annexb_sha256": checksum})
    require(earlier.hexdigest() == previous_hash, "AU4/AU5 prefix changed original AUs 0–3")
    return statuses


def headers_for_au(trace, fixture, inventory, au, qp_base):
    packets = re.split(r"(?m)^\[trace_headers @ [^\]]+\] Packet: \d+ bytes[^\n]*\n", trace)[1:]
    sections = re.split(r"\[trace_headers @ [^\]]+\] Slice Header\n", packets[au])[1:]
    require(len(sections) == 8, f"native AU{au} VCL count changed")
    result = []
    for index, body in enumerate(sections):
        events = re.findall(r"(?m)^\[trace_headers @ [^\]]+\]\s+(\d+)\s+(\w+)\s+[01]+ = (-?\d+)", body)
        values = {name: int(value) for _, name, value in events}
        config = {"slice_type": 6, "pic_parameter_set_id": 2, "frame_num": 2, "pic_order_cnt_lsb": au - 3,
                  "cabac_init_idc": 0, "direct_spatial_mv_pred_flag": 1, "disable_deblocking_filter_idc": 1,
                  "num_ref_idx_l0_active_minus1": 0, "num_ref_idx_l1_active_minus1": 0,
                  "ref_pic_list_modification_flag_l0": 0, "ref_pic_list_modification_flag_l1": 0, "nal_ref_idc": 0}
        require(all(values[name] == expected for name, expected in config.items()), f"native AU{au} reference/CABAC header changed")
        align = [int(bit) + 1 for bit, name, value in events if name == "cabac_alignment_one_bit" and value == "1"]
        require(align and align[-1] > 8 and align[-1] % 8 == 0, f"native AU{au} CABAC is not byte-aligned")
        start, offset = values["first_mb_in_slice"], align[-1] // 8 - 1
        rbsp = first_rtl.BASE.row.original_nal(fixture, inventory, {"au": au, "first_mb": start})
        cabac = rbsp[offset:]
        result.append({"slice_number": index + 1, "first_mb": start, "pps_id": values["pic_parameter_set_id"],
                       "slice_qp_y": qp_base[2] + values["slice_qp_delta"], "cabac_init_idc": values["cabac_init_idc"],
                       "cabac_rbsp_byte_offset": offset, "cabac_payload_bytes": len(cabac),
                       "cabac_payload_sha256": sha256(cabac).hexdigest(), "initial_cabac_offset": int.from_bytes(cabac[:2], "big") >> 7})
    require(result[0]["first_mb"] == 0 and [item["first_mb"] for item in result] == sorted({item["first_mb"] for item in result}),
            f"native AU{au} slice order differs")
    for index, item in enumerate(result):
        item["last_mb"] = (result[index + 1]["first_mb"] if index + 1 < len(result) else au2.TOTAL) - 1
    return result


def stock_reference_check(ffmpeg, prefix, inventory, pictures, log):
    command = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-v", "repeat+debug", "-xerror", "-threads", "1", "-debug", "mmco",
               "-f", "h264", "-i", prefix, "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo", "-pix_fmt", "yuv420p",
               "-threads:v", "1", "-f", "rawvideo", "-"]
    with log.open("xb") as error:
        raw = subprocess.run(command, stdout=subprocess.PIPE, stderr=error, check=True, timeout=120).stdout
    order = sorted(range(6), key=lambda index: inventory["packets"][index]["display_index"])
    require(len(raw) == len(order) * au2.FRAME_BYTES, "stock six-AU decode has an unexpected picture count")
    hashes = {au: sha256(raw[index * au2.FRAME_BYTES:(index + 1) * au2.FRAME_BYTES]).hexdigest() for index, au in enumerate(order)}
    text = log.read_text()
    snapshots = stock_sets(text, pictures)
    poc_zero, = set(int(value) for value in re.findall(r"\d+ fn:0 poc:(-?\d+) 0x[0-9a-f]+$", text, re.M))
    return hashes, snapshots, poc_zero


class PictureTrace:
    def __init__(self, slices, heads):
        self.slices = slices
        self.heads = heads
        self.current = None
        self.ordinal = 0
        self.mb_next = 0
        self.shape = [Counter() for _ in slices]
        self.refs = [Counter() for _ in slices]
        self.syntax = [sha256() for _ in slices]
        self.terminates = [None] * len(slices)
        self.samples = {}
        self.cabac = defaultdict(dict)

    def drain_macroblock(self):
        if self.current is None:
            return
        mb, fields, grid, subs = self.current
        skipped, direct, intra, *flags = fields
        if intra:
            geometry = "intra8" if flags[5] else "intra4_or_16"
        else:
            geometry, = [name for name, enabled in zip(("16x16", "16x8", "8x16", "8x8"), flags[:4], strict=True) if enabled]
        dirs = defaultdict(set)
        for list_id, subblock, index, poc, _, _ in grid:
            require(0 <= subblock < 16 and list_id in (0, 1) and index == 0 and poc == self.heads[list_id] and
                    list_id not in dirs[subblock], f"unexpected original reference at MB{mb} cell {subblock}")
            dirs[subblock].add(list_id)
            self.refs[self.ordinal][f"L{list_id}"] += 1
        require((not dirs and intra) or (len(dirs) == 16 and not intra), f"incomplete motion list coverage at original MB{mb}")
        distinct = {tuple(sorted(lists)) for lists in dirs.values()}
        category = "intra" if intra else "L0" if distinct == {(0,)} else "L1" if distinct == {(1,)} else "Bi" if distinct == {(0, 1)} else "mixed"
        summary = self.shape[self.ordinal]
        summary[f"geometry_{geometry}"] += 1
        summary[f"direction_{category}"] += 1
        if direct:
            summary["spatial_direct"] += 1
        if skipped:
            summary["skip"] += 1
        if not intra and flags[4] & 15 and not flags[5]:
            summary["coded_inter4_luma"] += 1
        if subs:
            summary["coded_grid"] += 1
        checkpoints = self.cabac.pop(mb, {})
        require("terminate" in checkpoints and "skip" in checkpoints, f"missing original CABAC checkpoint at MB{mb}")
        self.syntax[self.ordinal].update(json.dumps([mb, fields, grid, subs, checkpoints], separators=(",", ":")).encode() + b"\n")
        key = "first_" + category.lower()
        if key not in self.samples and category != "intra":
            self.samples[key] = {"address": mb, "geometry": geometry, "skipped": bool(skipped), "direct": bool(direct),
                                 "original_motion_grid": grid, "cabac": checkpoints, "native_subparts": subs}
        self.mb_next += 1

    def macroblock(self, mb, fields):
        self.drain_macroblock()
        require(mb == self.mb_next, "native two-reference picture has missing or repeated macroblocks")
        if mb > self.slices[self.ordinal]["last_mb"]:
            self.ordinal += 1
        require(len(fields) == 16 and fields[-5:] == [1, 1, 1, 0, 1], f"native two-reference configuration changed at MB{mb}")
        self.current = mb, fields, [], []

    def detail(self, kind, values):
        mb, *event = values
        if kind == "NEXT_MB":
            self.macroblock(mb, event)
        elif kind == "PICTURE_END":
            ordinal, bits, cod_range, offset = event
            expected = self.slices[ordinal - 1]
            require(mb == expected["last_mb"] and expected["cabac_payload_bytes"] == (bits + 7) // 8,
                    "original two-reference VCL end or byte drain differs")
            self.terminates[ordinal - 1] = [mb, bits, cod_range, offset, 1]
        else:
            require(self.current is not None and self.current[0] == mb, "reference trace is detached from its native macroblock")
            self.current[2 if kind == "NEXT_GRID" else 3].append(event)

    def summary(self):
        self.drain_macroblock()
        require(self.mb_next == au2.TOTAL and all(self.terminates) and not self.cabac, "incomplete native two-reference source trace")
        return {"slices": [{**expected, "native_positive_terminate": end, "mode_counts": dict(sorted(shapes.items())),
                            "actual_reference_subblock_uses": dict(sorted(refs.items())), "cabac_and_reference_trace_sha256": signature.hexdigest()}
                           for expected, end, shapes, refs, signature in zip(self.slices, self.terminates, self.shape, self.refs, self.syntax, strict=True)],
                "actual_first_modes": self.samples}


def trace(raw, audits):
    with raw.open() as stream:
        for line in stream:
            if record := REFERENCE_TAG.search(line):
                event, poc, values = record.groups()
                audits[NATIVE_POC[int(poc)]].detail(event, list(map(int, values.split())))
            elif record := CABAC_TAG.search(line):
                poc, mb, phase, values = record.groups()
                if int(poc) in NATIVE_POC:
                    audits[NATIVE_POC[int(poc)]].cabac[int(mb)][phase] = list(map(int, values.split()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "au2_oracle", "fixture", "headers", "reference_au0", "reference_au3"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    proof = json.loads(SOURCE.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    inventory = json.loads(manifest_path.read_text())
    require(digest(args.au2_oracle / au2.REPORT) == digest(SOURCE) and digest(manifest_path) == proof["packet_manifest_sha256"],
            "expected original AU2 source taps and Sony packet manifest")
    config = args.headers.read_text()
    pictures = sony_pictures(config, inventory)[:6]
    require(set(field(config, "weighted_bipred_idc")) == {0}, "unexpected weighted biprediction in original Sony source")
    prefix = args.work / "private-original-au0-through-au5.h264"
    manifests = native_prefix(args.fixture, inventory, prefix, proof["source_prefix_sha256"])
    hashes, snapshots, bias = stock_reference_check(args.ffmpeg, prefix, inventory, pictures, args.work / "stock-dpb.log")
    i_proof, p_proof = json.loads(I_PROOF.read_text()), json.loads(P_PROOF.read_text())
    require(hashes[0] == digest(args.reference_au0) == i_proof["stock_i420_sha256"] and
            hashes[3] == digest(args.reference_au3) == p_proof["assembled_i420_sha256"], "stock AU0/AU3 reference bytes differ")
    _, qp_base, _, offsets = first_rtl.BASE.trace_sources(args.headers)
    body = Vectors()
    audits, references = {}, {}
    for picture, snapshot in zip(pictures, snapshots, strict=True):
        au = picture.surface
        if au in AUS:
            heads = default_heads(body.dpb, picture)
            require([item.surface for item in heads] == [0, 3], "native AU4/AU5 default reference order changed")
            reference_pocs = [item.poc + bias for item in heads]
            audits[au] = PictureTrace(headers_for_au(config, args.fixture, inventory, au, qp_base), reference_pocs)
            references[au] = [{"list": index, "entry": 0, "reference_au": item.surface, "signed_poc": item.poc,
                               "ffmpeg_ref_poc": reference_pocs[index], "reference_i420_sha256": hashes[item.surface]}
                              for index, item in enumerate(heads)]
        body.picture(picture)
        require(sorted((item.frame_num, item.poc) for item in body.dpb) == snapshot, f"original AU{au} stock DPB snapshot differs")
    source = args.work / "src"
    shutil.copytree(args.au2_oracle / "src", source)
    source_hashes = instrument(source, proof["source_taps_sha256"])
    au2.BASE.command(["make", "-j1"], source, args.work / "build.log")
    raw = args.work / "private-original-au4-au5-trace.log"
    au2.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                      "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, raw)
    trace(raw, audits)
    results = []
    for au in AUS:
        packet = inventory["packets"][au]
        results.append({"native_au": au, "presentation_index": packet["display_index"], "pts": packet["pts"], "dts": packet["dts"],
                        "stock_i420_sha256": hashes[au], "native_references": references[au], **audits[au].summary()})
    output = args.work / "sony-b-au4-au5-two-reference-source.json"
    output.write_text(json.dumps({"packet_manifest_sha256": digest(manifest_path), "time_base": inventory["time_base"],
                                  "original_six_access_units_sha256": digest(prefix), "access_units": manifests,
                                  "sealed_au2_picture_source_sha256": digest(SOURCE), "source_taps_sha256": source_hashes,
                                  "reference_proof_sha256": {"0": digest(I_PROOF), "3": digest(P_PROOF)}, "native_pps_id": 2,
                                  "chroma_qp_offsets": offsets[2], "pictures": results}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
