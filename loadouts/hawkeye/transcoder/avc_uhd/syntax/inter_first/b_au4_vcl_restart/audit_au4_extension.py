#!/usr/bin/env python3
"""Extract directed AU4/AU5 decoder checkpoints from the sealed native Sony source audit."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b_two_reference_source"))
import audit_sony_b_two_reference as source


SOURCE = HERE.parent / "b_two_reference_source/sony-b-au4-au5-two-reference-source.json"
DERIVED_SLICE_FIELDS = {"native_positive_terminate", "mode_counts", "actual_reference_subblock_uses",
                        "cabac_and_reference_trace_sha256"}


class ExtensionTrace(source.PictureTrace):
    def __init__(self, picture):
        super().__init__([{name: value for name, value in item.items() if name not in DERIVED_SLICE_FIELDS}
                          for item in picture["slices"]],
                         [item["ffmpeg_ref_poc"] for item in picture["native_references"]])
        self.au = picture["native_au"]
        self.checkpoints = {}

    def drain_macroblock(self):
        if self.current is None:
            return
        mb, fields, grid, subparts = self.current
        skipped, direct, intra, *flags = fields
        slice_header = self.slices[self.ordinal]
        geometry = [shape for shape, active in zip(("16x16", "16x8", "8x16", "8x8"), flags[:4], strict=True)
                    if active]
        reference_lists = {record[0] for record in grid}
        candidates = {
            "vcl3_restart": self.au == 4 and self.ordinal == 2 and mb == slice_header["first_mb"],
            "first_coded_inter_luma_4x4": self.au == 4 and self.ordinal >= 2 and not intra and flags[4] & 15 and not flags[5],
            "first_coded_grid": self.au == 4 and self.ordinal >= 2 and bool(subparts),
            "first_intra_8x8": self.au == 4 and self.ordinal >= 2 and intra and flags[5],
            "first_l1": self.au == 4 and self.ordinal >= 2 and 1 in reference_lists,
            "vcl1_restart_l1": self.au == 5 and self.ordinal == 0 and mb == slice_header["first_mb"] and reference_lists == {1},
            "vcl2_restart_l1": self.au == 5 and self.ordinal == 1 and mb == slice_header["first_mb"] and reference_lists == {1},
        }
        for name, matches in candidates.items():
            if not matches or name in self.checkpoints:
                continue
            masks = {}
            for list_id, cell, index, poc, x, y in grid:
                key = (list_id, index, poc, x, y)
                masks[key] = masks.get(key, 0) | (1 << cell)
            self.checkpoints[name] = {
                "slice_number": slice_header["slice_number"], "mb_address": mb,
                "slice_cabac_payload_sha256": slice_header["cabac_payload_sha256"],
                "skipped": bool(skipped), "spatial_direct": bool(direct),
                "geometry": "intra8" if intra else geometry[0], "coded_block_pattern": flags[4],
                "transform_8x8": bool(flags[5]), "qp_y": flags[6], "qp_delta": flags[7],
                "motion": [{"list": key[0], "entry": key[1], "ffmpeg_ref_poc": key[2],
                            "quarter_pel_xy": list(key[3:]), "cell_mask": mask} for key, mask in sorted(masks.items())],
                "native_subparts": subparts,
                "cabac": self.cabac[mb].copy(),
            }
        super().drain_macroblock()


def stock_checkpoints(ffmpeg, prefix, order, pictures, audits):
    command = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-f", "h264",
               "-i", prefix, "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo", "-pix_fmt", "yuv420p",
               "-threads:v", "1", "-f", "rawvideo", "-"]
    raw = memoryview(subprocess.check_output(command, timeout=120))
    frame_bytes = source.au2.FRAME_BYTES
    source.require(len(raw) == len(order) * frame_bytes, "unexpected six-AU stock picture count")
    for index, au in enumerate(order):
        if au not in audits:
            continue
        raster = raw[index * frame_bytes:(index + 1) * frame_bytes]
        source.require(sha256(raster).hexdigest() == pictures[au]["stock_i420_sha256"], f"native AU{au} stock raster changed")
        for checkpoint in audits[au].checkpoints.values():
            mb = checkpoint["mb_address"]
            planes, = source.au2.macroblocks(raster, mb, mb)
            checkpoint["stock_reconstructed_plane_sha256"] = dict(zip(("Y", "Cb", "Cr"),
                                                                        (sha256(plane).hexdigest() for plane in planes),
                                                                        strict=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("trace", "prefix", "manifest", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    ffmpeg = shutil.which(args.ffmpeg)
    source.require(ffmpeg is not None, "stock FFmpeg executable not found")
    original = json.loads(SOURCE.read_text())
    source.require(source.digest(args.manifest) == original["packet_manifest_sha256"], "Sony packet manifest changed")
    source.require(source.digest(args.prefix) == original["original_six_access_units_sha256"], "original six Sony AUs changed")
    inventory = json.loads(args.manifest.read_text())
    order = sorted(range(6), key=lambda index: inventory["packets"][index]["display_index"])
    pictures = {picture["native_au"]: picture for picture in original["pictures"]}
    audits = {au: ExtensionTrace(picture) for au, picture in pictures.items()}
    source.trace(args.trace, audits)
    for au, audit in audits.items():
        source.require(audit.summary() == {key: pictures[au][key] for key in ("slices", "actual_first_modes")},
                       f"native AU{au} CABAC and reference trace changed")
    source.require(set(audits[4].checkpoints) == {"vcl3_restart", "first_coded_inter_luma_4x4", "first_coded_grid",
                                               "first_intra_8x8", "first_l1"} and
                   set(audits[5].checkpoints) == {"vcl1_restart_l1", "vcl2_restart_l1"},
                   "an expected decoder checkpoint is absent")
    stock_checkpoints(ffmpeg, args.prefix, order, pictures, audits)
    result = {
        "schema": "sony-au4-au5-extension-source-v1",
        "source_audit_sha256": source.digest(SOURCE),
        "original_six_access_units_sha256": original["original_six_access_units_sha256"],
        "packet_manifest_sha256": original["packet_manifest_sha256"],
        "stock_ffmpeg_sha256": source.digest(Path(ffmpeg)),
        "pictures": [{"native_au": au, "stock_i420_sha256": pictures[au]["stock_i420_sha256"],
                      "checkpoints": audit.checkpoints} for au, audit in audits.items()],
    }
    with args.output.open("x") as output:
        json.dump(result, output, indent=2)
        output.write("\n")
    print(args.output)


if __name__ == "__main__":
    main()
