#!/usr/bin/env python3
"""Replay Sony MB8674 luma CABAC bits from the stock post-QP checkpoint."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from test_original_i16_ac import EPB
from test_original_i16_dc import CABAC, HERE, SCAN_TO_RASTER, digest, require, stage_arithmetic


PREFIX_SHA = "420ae30811d9c27cecaac8b723421c7d9b8fa0f69289eb7b138732d34184bf34"
SLICE_SHA = "c2bf61bd09d983c1f9eb9af4de1ee664e216efebacaa988b4a73bd39de00d80c"
PAYLOAD_SHA = "86ce29d69e8e43c18773e3af98fda75951435b108b0b3097c81a55dd18332b73"
BENCH = HERE / "inter_luma4_native_tb.sv"
RECEIPT = HERE / "sony-inter-luma4-mb8674.json"
RECONSTRUCT = HERE.parent / "syntax/inter_first/reconstruct/avc_uhd_inter_luma4_reconstruct.sv"


def folded(values, widths):
    packed = 0
    for value, width in zip(values, widths, strict=True):
        packed = (packed << width) | (value & ((1 << width) - 1))
    return packed


def source_payload(prefix):
    require(digest(prefix) == PREFIX_SHA, "expected the original Sony Annex B access-unit prefix")
    slices = [EPB.sub(b"\x00\x00", unit[1:]) for unit in prefix.read_bytes().split(b"\x00\x00\x00\x01")
              if unit and unit[0] & 31 == 1]
    original, = [rbsp for rbsp in slices if sha256(rbsp).hexdigest() == SLICE_SHA]
    payload = original[8:]
    require(sha256(payload).hexdigest() == PAYLOAD_SHA, "original Sony slice CABAC payload differs")
    return payload


def pixel_tiles(raster):
    for quadrant_y in (0, 2):
        for quadrant_x in (0, 2):
            for tile_y in (quadrant_y, quadrant_y + 1):
                for tile_x in (quadrant_x, quadrant_x + 1):
                    tile = bytes(raster[(4 * tile_y + y) * 16 + 4 * tile_x + x] for y in range(4) for x in range(4))
                    yield tile[::-1].hex()


def prepare(prefix, trace, output):
    payload = source_payload(prefix)
    text = trace.read_text()
    seed, = re.findall(r"HAWKEYE_MB8674_LUMA4_SEED (\d+) (\d+) (\d+) ([0-9a-f]{920})\b", text)
    start, seed_range, seed_offset = map(int, seed[:3])
    require((start, seed_range, seed_offset) == (33446, 264, 98), "original luma seed differs")
    contexts = bytes.fromhex(seed[3])
    cbf = [tuple(map(int, row.split())) for row in re.findall(r"HAWKEYE_MB8674_CBF ((?:\d+ ){9}\d+)\b", text)]
    require([row[0] for row in cbf] == list(range(16)) and [row[3] for row in cbf] == [1] * 15 + [0] and
            cbf[-1][5:8] == (33589, 320, 212), "incomplete original 4x4 coded-block trace")
    blocks = [[0] * 16 for _ in range(16)]
    masks = [0] * 16
    for block, scan, level in re.findall(r"HAWKEYE_NEXT_LEVEL 3 8674 2 (\d+) (\d+) (-?\d+)", text):
        index, position, value = int(block), int(scan), int(level)
        require(not (masks[index] & (1 << position)) and value != 0, "invalid original coefficient record")
        masks[index] |= 1 << position
        blocks[index][SCAN_TO_RASTER[position]] = value
    require([bool(mask) for mask in masks] == [bool(row[3]) for row in cbf] and sum(m.bit_count() for m in masks) == 26,
            "incomplete source-pinned 4x4 levels")
    (qp, weights), = re.findall(r"HAWKEYE_MB8674_LUMA4_WEIGHTS (\d+) ([0-9a-f]{32})\b", text)
    require(int(qp) == 19, "original 4x4 inter QP differs")
    prediction, = re.findall(r"HAWKEYE_NEXT_PRED 3 8674 0 ([0-9a-f]{512})\b", text)
    reconstruction, = re.findall(r"HAWKEYE_NEXT_RECON 3 8674 0 ([0-9a-f]{512})\b", text)
    output.mkdir(mode=0o700)
    paths = {name: output / f"{name}.hex" for name in ("contexts", "source", "cbf", "blocks", "weights", "prediction", "pixels")}
    paths["contexts"].write_text("\n".join(f"{byte:02x}" for byte in contexts) + "\n")
    paths["source"].write_text("\n".join(f"{byte:02x}" for byte in payload) + "\n")
    paths["cbf"].write_text("\n".join(f"{folded(row[1:8], (9, 7, 1, 7, 16, 9, 9)):015x}" for row in cbf) + "\n")
    block_data = [f"{folded((mask, *reversed(block)), (16,) * 17):068x}" for mask, block in zip(masks, blocks, strict=True)]
    paths["blocks"].write_text("\n".join(block_data) + "\n")
    paths["weights"].write_text(bytes.fromhex(weights)[::-1].hex() + "\n")
    paths["prediction"].write_text("\n".join(pixel_tiles(bytes.fromhex(prediction))) + "\n")
    paths["pixels"].write_text("\n".join(pixel_tiles(bytes.fromhex(reconstruction))) + "\n")
    digest_map = {name: digest(path) for name, path in paths.items()}
    parameters = [f"+range={seed_range}", f"+offset={seed_offset}", f"+start={start}", f"+end={cbf[-1][5]}", f"+qp={qp}"]
    return [*parameters, *(f"+{name}={path}" for name, path in paths.items())], digest_map


def run(prefix, trace, output, verilator):
    flags, stimuli = prepare(prefix, trace, output)
    arithmetic = output / "avc_cabac_bin_decoder.sv"
    stage_arithmetic(arithmetic)
    sources = [arithmetic, BENCH, RECONSTRUCT, HERE.parent / "avc_uhd_inverse_scale.sv",
               HERE.parent / "avc_uhd_reconstruct_block.sv",
               *[HERE / f"{name}.sv" for name in ("avc_cabac_inter_luma4", "avc_cabac_i16_dc_map", "avc_cabac_i16_dc_level")]]
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[2] / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    obj = output / "obj"
    with (output / "build.log").open("w") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "--top-module", BENCH.stem,
                        "--Mdir", obj, "-Wno-TIMESCALEMOD", f"-I{CABAC}", *sources], env=environment,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    rows = []
    for gap in (0, 3):
        execution = subprocess.run([obj / f"V{BENCH.stem}", *flags, f"+gap={gap}"], cwd=output,
                                   text=True, capture_output=True, timeout=30)
        (output / f"run-{gap}.log").write_text(execution.stdout + execution.stderr)
        execution.check_returncode()
        observed, = re.findall(r"^INTER_LUMA4_NATIVE_PASS (.+)$", execution.stdout, re.M)
        rows.append({key: int(value) for key, value in (item.split("=") for item in observed.split())})
    result = {"scope": "original Sony P MB8674 4x4 luma from stock CABAC seed and native motion predictor",
              "physical_hardware": False, "native_prefix_sha256": PREFIX_SHA, "slice_rbsp_sha256": SLICE_SHA,
              "cabac_payload_sha256": PAYLOAD_SHA, "private_vector_sha256": stimuli,
              "compiled_sources_sha256": {path.name: digest(path) for path in sources}, "observations": rows}
    target = output / RECEIPT.name
    target.write_text(json.dumps(result, indent=2) + "\n")
    if RECEIPT.exists():
        require(result == json.loads(RECEIPT.read_text()), "inter 4x4 replay differs from the checked receipt")
    print(target)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("native_prefix", "stock_trace", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    run(args.native_prefix, args.stock_trace, args.output, args.verilator)
