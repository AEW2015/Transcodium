"""Inventory native VCL slice headers and macroblock tools of Sony AU3."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "p_full_slice"))
import test_sony_full_first_p_slice as full

BASE, RASTER = full.BASE, full.RASTER
COLUMNS, ROWS = 240, 135
SOURCE_AU = 3


def picture_headers(headers, fixture, manifest):
    trace = headers.read_text()
    packets = re.split(r"(?m)^\[trace_headers @ [^\]]+\] Packet: \d+ bytes[^\n]*\n", trace)[1:]
    section = re.split(r"\[trace_headers @ [^\]]+\] Slice Header\n", packets[SOURCE_AU])[1:]
    _, qp_base, _, _ = BASE.trace_sources(headers)
    slices = []
    for ordinal, body in enumerate(section):
        fields = re.findall(r"(?m)^\[trace_headers @ [^\]]+\]\s+(\d+)\s+(\w+)\s+[01]+ = (-?\d+)", body)
        first_fields = {name: int(value) for _, name, value in fields if name != "cabac_alignment_one_bit"}
        align = [int(position) for position, name, value in fields if name == "cabac_alignment_one_bit" and value == "1"]
        BASE.require(align and align[-1] % 8 == 7, "expected byte-aligned native CABAC payload")
        address = first_fields["first_mb_in_slice"]
        pps = first_fields["pic_parameter_set_id"]
        offset = (align[-1] + 1)//8 - 1
        rbsp = BASE.row.original_nal(fixture, manifest, {"au": SOURCE_AU, "first_mb": address})
        BASE.require((first_fields["slice_type"], pps, first_fields["pic_order_cnt_lsb"], first_fields["cabac_init_idc"],
                      first_fields["disable_deblocking_filter_idc"]) == (5, 3, 3, 0, 1)
                     and address % COLUMNS == 0 and len(rbsp) > offset, "unexpected native P slice metadata")
        slices.append({
            "slice_index": ordinal, "first_mb": address, "first_mb_y": address//COLUMNS, "picture_pixel_y": 16*(address//COLUMNS),
            "raw_slice_type": first_fields["slice_type"], "pps_id": pps,
            "cabac_init_idc": first_fields["cabac_init_idc"], "slice_qp_y": qp_base[pps] + first_fields["slice_qp_delta"],
            "deblocking_filter_idc": first_fields["disable_deblocking_filter_idc"],
            "ref_l0_count_override": first_fields.get("num_ref_idx_l0_active_minus1"), "cabac_rbsp_byte_offset": offset,
            "rbsp_bytes": len(rbsp), "rbsp_sha256": sha256(rbsp).hexdigest(),
            "cabac_payload_bytes": len(rbsp) - offset, "cabac_payload_sha256": sha256(rbsp[offset:]).hexdigest(),
            "initial_cabac_offset": int.from_bytes(rbsp[offset:offset+2], "big") >> 7,
        })
    BASE.require(len(slices) == 8 and [item["first_mb"] for item in slices] ==
                 [0, 3840, 7920, 12000, 16080, 20160, 24240, 28320], "native slice starts differ")
    for index, item in enumerate(slices):
        end = slices[index+1]["first_mb"] if index+1 < len(slices) else COLUMNS * ROWS
        item.update(last_mb=end - 1, macroblocks=end - item["first_mb"], rows=(end - item["first_mb"])//COLUMNS)
    return slices


def inventory(slices, log):
    text = log.read_text()
    types = {int(address): kind for address, kind in re.findall(r"HAWKEYE_P_ROW_TYPE (\d+) (\S+)", text)}
    skips = {int(address) for address in re.findall(r"HAWKEYE_P_RASTER_SKIP (\d+)", text)}
    transforms = {int(address): (int(cbp), bool(int(tx)))
                  for address, cbp, tx in re.findall(r"HAWKEYE_P_PICTURE_TRANSFORM (\d+) (\d+) (\d+)", text)}
    subparts = {(int(address), int(part)): kind
                for address, part, kind in re.findall(r"HAWKEYE_P_ROW_SUBPART (\d+) (\d+) (\S+)", text)}
    BASE.require(set(types).isdisjoint(skips) and set(types) | skips == set(range(COLUMNS * ROWS)) and
                 set(transforms) == set(types), "whole-picture inventory does not cover the original raster")
    for item in slices:
        counter, intra, outside = Counter(), [], []
        for address in range(item["first_mb"], item["last_mb"] + 1):
            kind = types.get(address, "P_Skip")
            cbp, tx = transforms.get(address, (0, False))
            if kind == "I_NxN" and tx:
                kind = "I_8x8"
            counter[kind] += 1
            if kind.startswith("I_"):
                intra.append({"address": address, "type": kind, "cbp": cbp, "transform_8x8": tx})
            small = kind == "P_8x8" and any(subparts.get((address, part)) != "8x8" for part in range(4))
            if kind not in ("I_8x8", "P_Skip", *RASTER.SHAPES) or small or (cbp & 15 and not tx):
                outside.append({"address": address, "type": kind, "cbp": cbp, "transform_8x8": tx,
                                "subparts": [subparts.get((address, part)) for part in range(4)] if kind == "P_8x8" else None})
        item.update(macroblock_types=dict(sorted(counter.items())), intra_macroblocks=intra, outside_current_geometry=outside)
    return slices


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("fixture", "headers", "probe_log"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    manifest = json.loads((args.fixture/"packet_manifest.json").read_text())
    result = inventory(picture_headers(args.headers, args.fixture, manifest), args.probe_log)
    print(json.dumps({"verified_access_unit": SOURCE_AU, "width": COLUMNS * 16, "height": ROWS * 16, "slices": result}, indent=2))
