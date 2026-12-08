#!/usr/bin/env python3
"""Check a banked macroblock row store with original Sony bottom-edge pixels."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[1]
TOP = "avc_i_row_neighbors"
ROW_RECEIPT = HERE.parent / "native_row/sony-native-first-row.json"
WIDTH, HEIGHT, MB_COLUMNS = 3840, 2160, 240


def require(ok, message):
    if not ok:
        raise ValueError(message)


def metadata(record):
    mb_type, tx8, _, _, cbp_luma, cbp_chroma, chroma_mode, luma_modes = record["header"]
    present = {(category, block) for category, block, _, _ in record["levels"]}
    modes = luma_modes >> 48 if tx8 else 0x2222
    bottom_luma = [((5, 8 if x < 2 else 12) in present) if tx8 else ((1, index) in present)
                   for x, index in enumerate((10, 11, 14, 15))]
    chroma_dc = [((3, index) in present) for index in (49, 50)]
    bottom_chroma = [((4, index) in present) for index in (18, 19, 34, 35)]
    value = modes | (int(mb_type != 0) << 16) | (tx8 << 17)
    value |= int(chroma_mode != 0) << 19
    value |= (cbp_luma >> 2) << 20
    value |= cbp_chroma << 22
    value |= int((0, 48) in present) << 24
    for index, flag in enumerate([*bottom_luma, *chroma_dc, *bottom_chroma], start=25):
        value |= int(flag) << index
    return value


def bottom_edges(image, y, x):
    y_start = (16*y + 15) * WIDTH + 16*x
    c_start = (8*y + 7) * (WIDTH // 2) + 8*x
    cb = WIDTH * HEIGHT + c_start
    cr = cb + (WIDTH // 2) * (HEIGHT // 2)
    return image[y_start:y_start + 16] + image[cb:cb + 8] + image[cr:cr + 8]


def vectors(work, frame, entropy, receipt):
    picture = frame.read_bytes()
    require(sha256(picture).hexdigest() == receipt["stock_pinned_full_i_picture_sha256"] and
            len(picture) == WIDTH * HEIGHT * 3 // 2, "expected the pinned original Sony I420 picture")
    records = entropy.read_bytes()
    require(sha256(records).hexdigest() == receipt["stock_normalized_entropy_sha256"],
            "expected the pinned independently decoded source-row entropy")
    observed = json.loads(records)
    require(len(observed) == MB_COLUMNS, "incomplete original row fields")
    expected = work / "private-edges.txt"
    source_edges = sha256()
    fields = sha256()
    with expected.open("x") as stream:
        for row in range(4):
            for x in range(MB_COLUMNS):
                edge = bottom_edges(picture, row, x)
                source_edges.update(edge)
                if row == 0:
                    side_data = metadata(observed[x])
                    fields.update(side_data.to_bytes(5, "little"))
                else:
                    side_data = int.from_bytes(sha256(f"row-metadata:{row}:{x}".encode()).digest()[:5], "little")
                    side_data &= (1 << 35) - 1
                print(side_data, edge[::-1].hex(), file=stream)
    return expected, source_edges.hexdigest(), fields.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private scratch directory")
    parser.add_argument("native_row_work", type=Path, help="verified native row runner output containing stock pixels and entropy")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    native = args.native_row_work
    row_receipt = json.loads(ROW_RECEIPT.read_text())
    private, pixel_digest, metadata_digest = vectors(work, native / "stock.i420", native / "ffmpeg-row-normalized.json",
                                                    row_receipt)
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    env = runpy.run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    sources = [HERE / f"{TOP}.sv", HERE / f"{TOP}_tb.cpp"]
    with (work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "2", "--Mdir", work / "obj",
                        "--top-module", TOP, *sources], env=env(verilator), stdout=output, stderr=subprocess.STDOUT,
                       check=True, timeout=120)
    observations = []
    for gap in (0, 3):
        report = subprocess.check_output([work / "obj" / f"V{TOP}", private, str(gap)], text=True, timeout=30)
        (work / f"gaps-{gap}.log").write_text(report)
        total, top, corners, restarts = map(int, report.split())
        require((total, top, corners, restarts) == (964, 720, 717, 2), "incomplete native previous-row coverage")
        observations.append({"gap_cycles": gap, "accepted_columns": total, "matched_top_entries": top,
                             "matched_top_right_entries": corners, "matched_top_left_corners": corners,
                             "same_decoder_slice_restarts": restarts})
    result = {"scope": "Previous-row store with stock Sony bottom samples and first-row source entropy metadata",
              "native_entropy_connected": False, "physical_hardware": False,
              "first_row_receipt_sha256": sha256(ROW_RECEIPT.read_bytes()).hexdigest(),
              "stock_image_sha256": row_receipt["stock_pinned_full_i_picture_sha256"],
              "stock_bottom_pixels_sha256": pixel_digest, "source_first_row_metadata_sha256": metadata_digest,
              "source_metadata_rows": 1, "additional_deterministic_metadata_rows": 3, "stock_sample_rows": 4,
              "compiled_sources_sha256": {source.name: sha256(source.read_bytes()).hexdigest() for source in sources},
              "observations": observations}
    destination = work / "sony-row-neighbors.json"
    destination.write_text(json.dumps(result, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
