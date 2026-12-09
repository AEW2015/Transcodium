#!/usr/bin/env python3
"""Seal the complete native AU4 VCL3 syntax and per-pixel oracle from original Sony bytes."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil

from probe_au4_restart import COLUMNS, HERE, REPORT, START as VCL2_START, LAST as VCL2_LAST, audit, probe


START, LAST = 7920, 11999
EXTENSION = HERE / "sony-b-au4-au5-extension-source.json"
DETAIL = "private-au4-third-vcl-details.json"
STOCK = "private-au4-first-three-vcls-stock.i420"
RESULT = "sony-b-au4-vcl3-source.json"


def instrument(source, previous):
    coord = audit.au2.ADDRESS
    old = f"(sl->poc_lsb == 1 && {coord} >= {VCL2_START} && {coord} <= {VCL2_LAST})"
    new = f"(sl->poc_lsb == 1 && {coord} >= {START} && {coord} <= {LAST})"
    hashes = {}
    for name, expected in previous.items():
        path = source / "libavcodec" / name
        audit.require(audit.digest(path) == expected, f"sealed VCL2 probe changed in {name}")
        text = path.read_text()
        audit.require(old in text, f"missing VCL2 guard in {name}")
        path.write_text(text.replace(old, new))
        hashes[name] = audit.digest(path)
    return hashes


def stock_strip(frame):
    result = bytearray()
    offset = 0
    for width, height in ((3840, 2160), (1920, 1080), (1920, 1080)):
        length = width * height
        result.extend(frame[offset:offset + length * (LAST + 1) // 32400])
        offset += length
    audit.require(len(frame) == offset and len(result) == (LAST + 1) * 384, "unexpected stock raster extent")
    return result


def inventory(records, frame, picture, checkpoints):
    audit.require(list(records) == list(range(START, LAST + 1)), "incomplete original third VCL trace")
    stock = audit.au2.macroblocks(frame, START, LAST)
    au0, au3 = (reference["ffmpeg_ref_poc"] for reference in picture["native_references"])
    modes, inter4 = Counter(), []
    syntax = sha256()
    for address, item in records.items():
        mb, = item["NEXT_MB"]
        reconstructed = tuple(bytes.fromhex(value) for _, value in sorted(item["RECON"]))
        audit.require(reconstructed == stock[address - START] and tuple(len(value) for _, value in sorted(item["PRED"])) ==
                      (512, 128, 128) and mb[-5:] == [1, 1, 1, 0, 1] and not mb[2] and not mb[6],
                      f"unsupported or non-stock original AU4 macroblock at MB{address}")
        grid = item["NEXT_GRID"]
        audit.require(len(grid) == 16 and all(cell[0] == 0 and cell[2:4] == [0, au0] for cell in grid),
                      f"unexpected original reference ownership at MB{address}")
        if mb[1]:
            audit.require(len(item["COLOCATED"]) == 4 and all(entry[1] == au3 for entry in item["COLOCATED"]) and
                          len({tuple(cell[4:]) for cell in grid}) == 1, f"unsupported original Direct at MB{address}")
        steps = {name: values for name, *values in item["CABAC"]}
        audit.require(steps["terminate"][3] == (address == LAST), f"positive terminate disagrees at original MB{address}")
        for key, enabled in (("skip", mb[0]), ("spatial_direct", mb[1]), ("geometry_16x16", mb[3]),
                             ("geometry_16x8", mb[4]), ("geometry_8x16", mb[5]), ("direction_L0", 1)):
            modes[key] += enabled
        if mb[7] & 15 and not mb[8]:
            inter4.append(address)
        syntax.update(json.dumps([address, mb, grid, item.get("SLICE_SUB", []), steps], separators=(",", ":")).encode() + b"\n")
    header = picture["slices"][2]
    terminal = [LAST, *steps["terminate"]]
    audit.require(terminal == header["native_positive_terminate"], "original third VCL CABAC stop differs")
    audit.require(syntax.hexdigest() == header["cabac_and_reference_trace_sha256"],
                  f"original third VCL syntax or reference inventory differs: {syntax.hexdigest()}")
    for name in ("vcl3_restart", "first_coded_inter_luma_4x4"):
        checkpoint = checkpoints[name]
        case = records[checkpoint["mb_address"]]
        hashes = {plane: sha256(bytes.fromhex(value)).hexdigest()
                  for plane, (_, value) in zip(("Y", "Cb", "Cr"), sorted(case["RECON"]), strict=True)}
        audit.require(hashes == checkpoint["stock_reconstructed_plane_sha256"] and
                      {name: values for name, *values in case["CABAC"]} == checkpoint["cabac"],
                      f"sealed checkpoint changed at {name}")
    audit.require(inter4[0] == checkpoints["first_coded_inter_luma_4x4"]["mb_address"] and
                  len(inter4) == header["mode_counts"]["coded_inter4_luma"], "native luma4 coverage differs")
    modes["coded_inter4_luma"] = len(inter4)
    audit.require(modes == header["mode_counts"], "native VCL3 mode inventory differs")
    return terminal, dict(modes), inter4, syntax.hexdigest()


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("output", "oracle", "reference", "fixture"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    pinned = HERE / REPORT
    previous, native, extension = (json.loads(path.read_text()) for path in (pinned, probe.SOURCE, EXTENSION))
    manifest = args.fixture / "packet_manifest.json"
    prefix = args.reference / "private-original-au0-through-au5.h264"
    ffmpeg = shutil.which(args.ffmpeg)
    audit.require(ffmpeg and audit.digest(Path(ffmpeg)) == extension["stock_ffmpeg_sha256"], "expected pinned stock FFmpeg")
    audit.require(audit.digest(args.oracle / REPORT) == audit.digest(pinned) and
                  audit.digest(args.reference / probe.SOURCE.name) == audit.digest(probe.SOURCE) and
                  audit.digest(prefix) == previous["prefix_sha256"] == native["original_six_access_units_sha256"] and
                  audit.digest(manifest) == native["packet_manifest_sha256"], "expected sealed probes and original six Sony AUs")
    args.output.mkdir(mode=0o700)
    source = args.output / "src"
    shutil.copytree(args.oracle / "src", source)
    hashes = instrument(source, previous["source_taps_sha256"])
    audit.au2.BASE.command(["nice", "-n", "15", "make", "-j1"], source, args.output / "build.log")
    trace = args.output / "private-original-au4-vcl3.log"
    audit.au2.BASE.command(["nice", "-n", "15", source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror",
                            "-threads", "1", "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.output, trace)
    records = probe.details(trace)[4]
    stock = probe.stock(ffmpeg, prefix, json.loads(manifest.read_text()), native)[4]
    picture = native["pictures"][0]
    terminal, modes, inter4, syntax = inventory(records, stock, picture, extension["pictures"][0]["checkpoints"])
    details, strip = args.output / DETAIL, args.output / STOCK
    details.write_text(json.dumps(records, separators=(",", ":")) + "\n")
    strip.write_bytes(stock_strip(stock))
    result = {"schema": "hawkeye-sony-au4-third-vcl-source-v1", "source_au": 4, "vcl_number": 3, "native_span": [START, LAST],
              "native_audit_sha256": audit.digest(probe.SOURCE), "extension_checkpoints_sha256": audit.digest(EXTENSION),
              "prior_vcl2_source_sha256": audit.digest(pinned), "prefix_sha256": audit.digest(prefix),
              "stock_ffmpeg_sha256": audit.digest(Path(ffmpeg)), "source_taps_sha256": hashes,
              "source_probe_sha256": audit.digest(Path(__file__)), "original_source_trace_details_sha256": audit.digest(details),
              "cabac_and_reference_trace_sha256": syntax, "stock_full_pic_i420_sha256": picture["stock_i420_sha256"],
              "stock_joined_i420_sha256": audit.digest(strip), "stock_joined_i420_bytes": strip.stat().st_size,
              "native_positive_terminate": terminal, "native_cabac_payload_bytes": picture["slices"][2]["cabac_payload_bytes"],
              "native_mode_counts": modes, "coded_luma4_mb_addresses": inter4}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(args.output / RESULT, flush=True)


if __name__ == "__main__":
    main()
