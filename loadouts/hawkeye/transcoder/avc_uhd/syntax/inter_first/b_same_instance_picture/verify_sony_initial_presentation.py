#!/usr/bin/env python3
"""Bind the initial Sony pictures and available rasters to original order and timestamps."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
sys.path.insert(0, str(AVC))
from test_display_order import vectors
from test_poc_type0 import field


I_PROOF = AVC / "syntax/native_picture/sony-native-i-picture.json"
P_PROOF = HERE.parent / "p_same_instance_picture/sony-p-same-instance-gap-0.json"
B_AGGREGATE = HERE.parent / "b_later_vcls/sony-b-eight-vcl-aggregate.json"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def initial_packets(headers, manifest):
    trace = headers.read_text()
    require(set(field(trace, "pic_order_cnt_type")) == {0} and set(field(trace, "log2_max_pic_order_cnt_lsb_minus4")) == {1} and
            not any(field(trace, key) for key in ("memory_management_control_operation", "delta_pic_order_cnt_bottom")),
            "unexpected original Sony picture-order syntax")
    traces = re.split(r"Packet: (\d+) bytes", trace)[1:13]
    require(len(traces) == 12, "expected six original Sony access units")
    rows, previous_lsb, previous_msb = [], 0, 0
    for au, packet in enumerate(manifest["packets"][:6]):
        length, trace = traces[au * 2:au * 2 + 2]
        timing = re.search(r"pts (-?\d+), dts (-?\d+), duration (\d+)", trace)
        require(timing and (int(length), *map(int, timing.groups())) ==
                (packet["avcc_bytes"], packet["pts"], packet["dts"], packet["duration"]), f"original AU {au} timing differs")
        vcl = [(kind, reference) for kind, reference in zip(field(trace, "nal_unit_type"), field(trace, "nal_ref_idc"), strict=True)
               if kind in (1, 5)]
        slices, poc = field(trace, "slice_type"), field(trace, "pic_order_cnt_lsb")
        require(all(len(values) == 8 and len(set(values)) == 1 for values in (vcl, slices, poc)),
                f"original AU {au} slice type or POC disagrees across slices")
        nal, reference = vcl[0]
        lsb = poc[0]
        msb = previous_msb
        if nal == 5:
            msb = 0
        elif previous_lsb - lsb >= 16:
            msb += 32
        elif lsb - previous_lsb > 16:
            msb -= 32
        if reference:
            previous_lsb, previous_msb = lsb, msb
        order = msb + lsb
        require(order == packet["display_index"] - manifest["packets"][0]["display_index"] and (nal == 5) == packet["idr"],
                f"original AU {au} POC and presentation index disagree")
        rows.append({"native_au": au, "slice_type": ("P", "B", "I")[slices[0] % 5], "idr": nal == 5, "nal_ref_idc": reference,
                     "poc_lsb": lsb, "signed_poc": order, "presentation_index": packet["display_index"],
                     "pts": packet["pts"], "dts": packet["dts"], "duration": packet["duration"]})
    require([row["slice_type"] for row in rows] == ["I", "B", "B", "P", "B", "B"], "initial Sony slice types changed")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("headers", type=Path)
    parser.add_argument("i_reference", type=Path)
    parser.add_argument("p_raster", type=Path)
    parser.add_argument("--b-proof", type=Path)
    parser.add_argument("--b-raster", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    require(bool(args.b_proof) == bool(args.b_raster), "provide the B proof and matching raster together")
    vectors(args.manifest)
    manifest = json.loads(args.manifest.read_text())
    metadata = initial_packets(args.headers, manifest)
    i_proof = json.loads(I_PROOF.read_text())
    p_proof = json.loads(P_PROOF.read_text())
    aggregate = json.loads(B_AGGREGATE.read_text())
    i_raster_hash, p_raster_hash = digest(args.i_reference), digest(args.p_raster)
    manifest_hash = digest(args.manifest)
    require(i_proof["source_packet_manifest_sha256"] == aggregate["packet_manifest_sha256"] == manifest_hash and
            i_proof["source_native_access_unit"] == 0 and i_proof["source_native_pts"] == metadata[0]["pts"] and
            args.i_reference.stat().st_size == args.p_raster.stat().st_size == 12441600 and
            all(item["reconstructed_i420_sha256"] == i_proof["stock_i420_sha256"] == i_raster_hash for item in i_proof["observations"]) and
            p_proof["assembled_i420_sha256"] == p_raster_hash and p_proof["visible_samples_matched"] == 12441600,
            "initial I reference or assembled P raster differs from the RTL receipts")
    metadata[0]["raster"] = {"origin": "stock_l1_reference_matching_prior_rtl_capture", "sha256": i_raster_hash,
                             "proof_sha256": digest(I_PROOF)}
    metadata[1]["vcl_coverage_sha256"] = digest(B_AGGREGATE)
    metadata[3]["raster"] = {"origin": "rtl_i420_capture", "sha256": p_raster_hash, "proof_sha256": digest(P_PROOF)}
    if args.b_proof:
        proof = json.loads(args.b_proof.read_text())
        raster_hash = digest(args.b_raster)
        require(proof["native_au"] == 1 and proof["packet_manifest_sha256"] == manifest_hash and
                proof["presentation_index"] == metadata[1]["presentation_index"] and
                proof["source_pts"] == metadata[1]["pts"] and proof["source_dts"] == metadata[1]["dts"] and
                args.b_raster.stat().st_size == 12441600 and any(obs["rasters_sha256"] == proof["stock_i420_sha256"] == raster_hash
                                                              for obs in proof["observations"]),
                "assembled B raster differs from native AU1 at its original presentation index")
        metadata[1]["raster"] = {"origin": "rtl_i420_capture", "sha256": raster_hash, "proof_sha256": digest(args.b_proof)}
    ordered = sorted(metadata, key=lambda row: row["presentation_index"])
    output = json.dumps({"packet_manifest_sha256": manifest_hash, "time_base": manifest["time_base"],
                         "unsigned_board_timestamp_offset_ticks": manifest["unsigned_board_timestamp_offset_ticks"],
                         "decode_order": [row["native_au"] for row in metadata],
                         "presentation_order": [row["native_au"] for row in ordered],
                         "presentation_order_with_raster": [row["native_au"] for row in ordered if "raster" in row],
                         "pictures_in_presentation_order": ordered}, indent=2) + "\n"
    if args.output:
        args.output.write_text(output)
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
