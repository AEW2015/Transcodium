#!/usr/bin/env python3
"""Prove full-raster UHD AV1 DC coding from six independently normalized camera pictures."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

import numpy as np

from replay_av1_1440 import BASE, CORE, DONOR, FFMPEG, digest, edit, stage_test

WIDTH, HEIGHT = 3840, 2160
LUMA_BYTES = WIDTH * HEIGHT
FRAME_BYTES = LUMA_BYTES * 3 // 2
COLS, ROWS = 60, 34


def sequence_header():
    template = bytes.fromhex("00000042abbfc3716be001")
    bits = "".join(f"{byte:08b}" for byte in template)
    assert int(bits[38:49], 2) == 1919 and int(bits[49:60], 2) == 1079
    bits = (bits[:24] + f"{12:05b}" + bits[29:30] + f"{11:04b}{11:04b}"
            + f"{WIDTH - 1:012b}{HEIGHT - 1:012b}" + bits[60:])
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def stage_core(source):
    staged = edit(source, "module av1_dc_gop1080 #(", "module av1_dc_gop2160 #(")
    staged = edit(staged, "input logic [8:0] recon_sb,", "input logic [10:0] recon_sb,")
    staged = edit(staged, "logic [10:0] x, y;", "logic [11:0] x, y;")
    staged = edit(staged, "logic [4:0] col, row;", "logic [5:0] col, row;")
    staged = edit(staged, "logic [8:0] block_index, input_block, input_row_base;",
                  "logic [10:0] block_index, input_block, input_row_base;")
    if staged.count("[0:509]") != 6 or staged.count("[0:29]") != 2:
        raise ValueError("Baseline SB memories changed")
    staged = staged.replace("[0:509]", "[0:2039]").replace("[0:29]", "[0:59]")
    staged = edit(staged, "logic [8:0] sum_read_address, write_block;", "logic [10:0] sum_read_address, write_block;")
    staged = edit(staged, "x==11'(1920-INPUT_BYTES) : x==11'(960-INPUT_BYTES)",
                  "x==12'(3840-INPUT_BYTES) : x==12'(1920-INPUT_BYTES)")
    staged = edit(staged, "y==1079 : y==539", "y==2159 : y==1079")
    staged = edit(staged, "else x<=x+11'(INPUT_BYTES);", "else x<=x+12'(INPUT_BYTES);")
    staged = edit(staged, "input_row_base<=input_row_base+9'd30;", "input_row_base<=input_row_base+11'd60;")
    staged = edit(staged, "input_block<=input_row_base+9'd30;", "input_block<=input_row_base+11'd60;")
    staged = edit(staged, "block_index==509", "block_index==2039")
    staged = edit(staged, "if(col==29)", "if(col==59)")
    staged = edit(staged, "else if(row+col<=1)", "else if(7'(row)+7'(col)<=1)")
    staged = edit(staged, "rounding_bias=row==16 ? (plane==0 ? 20'd1792 : 20'd448)",
                  "rounding_bias=row==33 ? (plane==0 ? 20'd1536 : 20'd384)")
    staged = edit(staged, "(row==16 ? 6'sd7 : 6'sd8)", "(row==33 ? 6'sd6 : 6'sd8)")
    staged = edit(staged, "        // The bottom edge contributes 14 instead of 16 luma context units.",
                  "        // The bottom edge contributes 12 instead of 16 luma context units.")
    start = staged.index("            MEAN_SELECT: if(row==16)")
    end = staged.index("            DC_DIFFERENCE:", start)
    staged = staged[:start] + """            MEAN_SELECT: begin
                // The last row is 48x64 luma and 24x32 chroma.
                if(row==33) source_mean<=plane==0 ? 8'(rounded_sum[19:10]/10'd3) :
                                                    8'(rounded_sum[17:8]/10'd3);
                else source_mean<=plane==0 ? rounded_sum[19:12] : rounded_sum[17:10];
                state<=DC_DIFFERENCE;
            end
""" + staged[end:]
    seq = sequence_header()
    prefix = b"\x12\x00\x0a" + bytes([len(seq)]) + seq
    start = staged.index("        case(i)", staged.index("function automatic logic [7:0] prefix_byte"))
    end = staged.index("        endcase", start)
    cases = "        case(i)\n" + "".join(f"            {i}: return 8'h{value:02x};\n" for i, value in enumerate(prefix))
    staged = staged[:start] + cases + "            default: return 8'h32;\n" + staged[end:]
    staged = edit(staged, "header_index==(phase==0 ? 15 : 2)", f"header_index==(phase==0 ? {len(prefix)} : 2)")
    staged = edit(staged, "// Autonomous fixed-profile 1920x1080, qindex 60, Main 8-bit 4:2:0 encoder.",
                  "// Native 3840x2160 Main 8-bit 4:2:0 DC encoder at qindex 60.")
    staged = edit(staged, "the bottom row has 56/28", "the bottom row has 48/24")
    return staged


def stage_uhd_test(source):
    staged = stage_test(source).replace("av1_dc_gop1440", "av1_dc_gop2160")
    staged = edit(staged, "2560 * 1440 * 3 / 2", "3840 * 2160 * 3 / 2")
    staged = edit(staged, "std::array<std::array<uint8_t, 3>, 920> colors;", "std::array<std::array<uint8_t, 3>, 2040> colors;")
    staged = edit(staged, "plane == 0 ? 2560 : 1280", "plane == 0 ? 3840 : 1920")
    staged = edit(staged, "plane == 0 ? 1440 : 720", "plane == 0 ? 2160 : 1080")
    staged = edit(staged, "(y / step) * 40 + x / step", "(y / step) * 60 + x / step")
    staged = edit(staged, "        uint64_t output_start = 0;", "        uint64_t input_end = 0;\n        uint64_t output_start = 0;")
    staged = edit(staged, "            if (dut.pixel_valid && dut.pixel_ready)\n                input_index += 4;",
                  "            if (dut.pixel_valid && dut.pixel_ready) {\n"
                  "                input_index += 4;\n"
                  "                if (input_index == pixels.size()) input_end = cycles + 1;\n"
                  "            }")
    staged = edit(staged, '                  << " " << output_start - start << "\\n";',
                  '                  << " " << input_end - start << " " << output_start - start << "\\n";')
    return staged


def nv12_fixture(out, index):
    archive = DONOR / "work/prores/held-out-camera-15s/reference"
    cfg = json.loads((archive / "manifest.json").read_text())
    source = archive / "input.nv12"
    if digest(source) != cfg["sha256"]["input.nv12"]:
        raise ValueError("Pinned UHD camera surface changed")
    i420 = out / "uhd-camera.i420"
    with source.open("rb") as raw, i420.open("wb") as output:
        for i in range(len(cfg["packets"])):
            frame = raw.read(FRAME_BYTES)
            if len(frame) != FRAME_BYTES:
                raise ValueError("Truncated UHD source")
            if index is not None and i != index:
                continue
            output.write(frame[:LUMA_BYTES])
            output.write(frame[LUMA_BYTES::2])
            output.write(frame[LUMA_BYTES + 1::2])
        if raw.read(1):
            raise ValueError("Unexpected trailing bytes in the UHD source")
    return i420, cfg["sha256"]["input.nv12"]


def verify_reference(source, recon):
    expected_bytes = 0
    with source.open("rb") as pixels, recon.open("rb") as output:
        for picture in range(source.stat().st_size // FRAME_BYTES):
            for plane in range(3):
                width, height, step = (WIDTH, HEIGHT, 64) if plane == 0 else (WIDTH // 2, HEIGHT // 2, 32)
                raw = np.frombuffer(pixels.read(width * height), dtype=np.uint8).reshape(height, width)
                result = np.frombuffer(output.read(width * height), dtype=np.uint8).reshape(height, width)
                means = np.zeros((ROWS, COLS), dtype=np.uint8)
                for row in range(ROWS):
                    for col in range(COLS):
                        cell = raw[row * step:(row + 1) * step, col * step:(col + 1) * step]
                        means[row, col] = (int(cell.sum()) + cell.size // 2) // cell.size
                expected = means.repeat(step, axis=0)[:height].repeat(step, axis=1)
                indices = np.nonzero(result != expected)
                if len(indices[0]):
                    y, x = (int(index[0]) for index in indices)
                    raise ValueError(f"RTL versus source mean mismatch on picture {picture}, plane {plane}, ({x},{y})")
                expected_bytes += width * height
    if recon.stat().st_size != expected_bytes:
        raise ValueError("UHD reconstructed size is incorrect")


def model_run(binary, source, out, name, no_stalls):
    capture, recon, trace = (out / f"{name}.{ext}" for ext in ("obu", "i420", "log"))
    invocation = [str(binary), str(source), str(capture), str(recon)]
    if no_stalls:
        invocation.append("--no-stalls")
    with trace.open("w") as log:
        subprocess.run(invocation, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=1200)
    rows = [list(map(int, row.split())) for row in trace.read_text().splitlines()]
    pictures = []
    for index, size, cycles, input_end, output_start in rows:
        if not 0 < input_end <= output_start < cycles:
            raise ValueError("Missing monotonic stage boundaries")
        pictures.append({"index": index, "encoded_bytes": size, "total_cycles": cycles,
                         "input_cycles": input_end, "encode_after_input_cycles": output_start - input_end,
                         "output_drain_cycles": cycles - output_start})
    return capture, recon, {"replay": invocation, "pictures": pictures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--input", type=Path, help="Use complete normalized 3840x2160 I420 pictures")
    parser.add_argument("--camera-index", type=int, choices=range(6), help="Encode a single camera picture for debug")
    opts = parser.parse_args()
    out = opts.output.resolve()
    out.mkdir(parents=True)
    if opts.input:
        source, original_nv12 = opts.input.resolve(), None
    else:
        source, original_nv12 = nv12_fixture(out, opts.camera_index)
    if source.stat().st_size % FRAME_BYTES or not source.stat().st_size:
        raise ValueError("The fixture must contain whole 3840x2160 I420 pictures")

    baseline = json.loads((BASE / "build-inputs.json").read_text())
    original = BASE / "sources" / CORE
    renderer = BASE / "sources/av1_tile_range_writer.sv"
    for pinned in (original, renderer):
        if digest(pinned) != baseline["built_sources"][pinned.name]:
            raise ValueError(f"Reference source changed: {pinned}")
    rtl = out / "av1_dc_gop2160.sv"
    rtl.write_text(stage_core(original.read_text()))
    bench = out / "test_dc_gop2160.cpp"
    bench.write_text(stage_uhd_test((DONOR / "sim/av1/test_dc_gop1080.cpp").read_text()))
    tool = Path(baseline["command"][0])
    command = [str(tool), "--assert", "--cc", "--exe", "--build", "-j", "3", "--top-module", "av1_dc_gop2160",
               "--Mdir", str(out / "obj"), "-GINPUT_BYTES=4", str(rtl), str(renderer), str(bench)]
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("w") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)

    binary = out / "obj/Vav1_dc_gop2160"
    capture, recon, stalled = model_run(binary, source, out, "stalled", no_stalls=False)
    unstall_capture, unstall_recon, unstall = model_run(binary, source, out, "continuous", no_stalls=True)
    if digest(capture) != digest(unstall_capture) or digest(recon) != digest(unstall_recon):
        raise ValueError("UHD output changed under backpressure")
    verify_reference(source, recon)
    decoders = {}
    for decoder in ("libdav1d", "libaom-av1"):
        decoded = out / f"{decoder}.i420"
        with (out / f"{decoder}.log").open("w") as log:
            subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", decoder,
                            "-i", str(capture), "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo",
                            str(decoded)], check=True, stdout=log, stderr=subprocess.STDOUT)
        decoders[decoder] = digest(decoded)
        if decoders[decoder] != digest(recon):
            expected = recon.read_bytes()
            actual = decoded.read_bytes()
            bad = next(((i, a, b) for i, (a, b) in enumerate(zip(expected, actual)) if a != b), None)
            raise ValueError(f"{decoder} reconstruction differs: {len(actual)} bytes, first mismatch {bad}")
    with (out / "headers.log").open("w") as log:
        subprocess.run([str(FFMPEG), "-nostdin", "-v", "info", "-f", "obu", "-i", str(capture),
                        "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"],
                       check=True, stdout=log, stderr=subprocess.STDOUT)
    headers = (out / "headers.log").read_text()
    for field, value in (("max_frame_width_minus_1", 3839), ("max_frame_height_minus_1", 2159),
                         ("seq_level_idx[0]", 12), ("use_128x128_superblock", 0)):
        if not re.search(re.escape(field) + rf"\s+[01]+\s+= {value}\b", headers):
            raise ValueError(f"Incorrect UHD field {field}={value}")
    receipt = {"scope": "Native UHD 8-bit Main Level 5.0 DC K/P/P, one tile; packed encoder model",
               "display_size": [WIDTH, HEIGHT], "superblocks": [COLS, ROWS], "bottom_rows_luma_chroma": [48, 24],
               "bottom_partition": "NONE", "input_word_bytes": 4,
               "source_sha256": digest(source), "source_nv12_sha256": original_nv12,
               "capture_sha256": digest(capture), "reconstruction_sha256": digest(recon), "decoders": decoders,
               "stalled": stalled, "continuous": unstall, "build": command,
               "source_files": {str(path): digest(path) for path in (original, renderer, rtl, bench)}}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
