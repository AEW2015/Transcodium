#!/usr/bin/env python3
"""Stage the known 1080p DC codec as an isolated 2560x1440 Main-profile experiment."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import subprocess

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DONOR = REPO.parent / "agilex5-hevc-av1"
FFMPEG = REPO.parent / "pcie_dp_ddr_overlay_a5_es/capture/tools/ffmpeg"
BASE = REPO / "build/hawkeye-integration/skip-headers"
WIDTH, HEIGHT = 2560, 1440
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2
CORE = "av1_dc_gop1080.sv"


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def edit(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Unexpected baseline near {old!r}")
    return text.replace(old, new)


def sequence_header():
    # The indexed fields precede the shared tool/color flags. Level 5.0
    # supplies the needed picture-size limit. Increase width syntax to 12
    # bits, then recompute sequence trailing byte alignment.
    template = bytes.fromhex("00000042abbfc3716be001")
    bits = "".join(f"{byte:08b}" for byte in template)
    assert int(bits[24:29], 2) == 8 and int(bits[38:49], 2) == 1919
    assert int(bits[49:60], 2) == 1079 and bits[-1] == "1"
    bits = (bits[:24] + f"{12:05b}" + bits[29:30] + f"{11:04b}{10:04b}"
            + f"{WIDTH - 1:012b}{HEIGHT - 1:011b}" + bits[60:])
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def stage_core(source):
    staged = edit(source, "module av1_dc_gop1080 #(", "module av1_dc_gop1440 #(")
    staged = edit(staged, "input logic [8:0] recon_sb,", "input logic [9:0] recon_sb,")
    staged = edit(staged, "logic [10:0] x, y;", "logic [11:0] x, y;")
    staged = edit(staged, "logic [4:0] col, row;", "logic [5:0] col;\n    logic [4:0] row;")
    staged = edit(staged, "logic [8:0] block_index, input_block, input_row_base;",
                  "logic [9:0] block_index, input_block, input_row_base;")
    if staged.count("[0:509]") != 6 or staged.count("[0:29]") != 2:
        raise ValueError("Baseline SB memories changed")
    staged = staged.replace("[0:509]", "[0:919]").replace("[0:29]", "[0:39]")
    staged = edit(staged, "logic [8:0] sum_read_address, write_block;", "logic [9:0] sum_read_address, write_block;")
    staged = edit(staged, "x==11'(1920-INPUT_BYTES) : x==11'(960-INPUT_BYTES)",
                  "x==12'(2560-INPUT_BYTES) : x==12'(1280-INPUT_BYTES)")
    staged = edit(staged, "y==1079 : y==539", "y==1439 : y==719")
    staged = edit(staged, "else x<=x+11'(INPUT_BYTES);", "else x<=x+12'(INPUT_BYTES);")
    staged = edit(staged, "input_row_base<=input_row_base+9'd30;", "input_row_base<=input_row_base+10'd40;")
    staged = edit(staged, "input_block<=input_row_base+9'd30;", "input_block<=input_row_base+10'd40;")
    staged = edit(staged, "block_index==509", "block_index==919")
    staged = edit(staged, "if(col==29)", "if(col==39)")
    staged = edit(staged, "else if(row+col<=1)", "else if(7'(row)+7'(col)<=1)")
    staged = edit(staged, "    logic signed [1:0] sign_top,sign_left,sign_new;",
                  "    wire bottom_row = row == 22;\n    logic signed [1:0] sign_top,sign_left,sign_new;")
    staged = edit(staged, "sign_new=magnitude==0 ? 0", "sign_new=bottom_row || magnitude==0 ? 0")
    # At the strict bottom edge the original ten-symbol partition CDF is
    # projected onto HORZ versus SPLIT. A left 64x32 changes context 0 to 2.
    staged = edit(staged, "0:begin lower=12631;alphabet=10;end // partition NONE",
                  "0:if (bottom_row) split=col==0 ? 9965 : 22533;\n"
                  "                  else begin lower=12631;alphabet=10;end // partition NONE")
    staged = edit(staged, "1:split=1097; // skip_txfm=0",
                  "1:begin\n                    split=bottom_row && col!=0 ? 16253 : 1097;\n"
                  "                    symbol_index=4'(bottom_row); // bottom rectangular DC prediction\n                end")
    staged = edit(staged, "else if(row==0) saved_prediction<=left_predictor;",
                  "else if(row==0) saved_prediction<=left_predictor;\n"
                  "                else if(bottom_row) saved_prediction<=8'((10'(top_predictor)*10'd2+10'(left_predictor)+10'd1)/10'd3);")
    staged = edit(staged, "MEAN_SELECT: if(row==16) begin",
                  "MEAN_SELECT: if(bottom_row) begin\n"
                  "                reconstructed<=saved_prediction;state<=NEXT_PLANE;\n"
                  "            end else if(1'b0) begin")
    staged = edit(staged, "rounding_bias=row==16 ?", "rounding_bias=1'b0 ?")
    staged = edit(staged, "(row==16 ? 6'sd7 : 6'sd8)", "6'sd8")
    seq = sequence_header()
    prefix = b"\x12\x00\x0a" + bytes([len(seq)]) + seq
    start = staged.index("        case(i)", staged.index("function automatic logic [7:0] prefix_byte"))
    end = staged.index("        endcase", start)
    new = "        case(i)\n" + "".join(f"            {i}: return 8'h{value:02x};\n" for i, value in enumerate(prefix))
    staged = staged[:start] + new + "            default: return 8'h32;\n" + staged[end:]
    staged = edit(staged, "header_index==(phase==0 ? 15 : 2)", f"header_index==(phase==0 ? {len(prefix)} : 2)")
    staged = edit(staged, "// Autonomous fixed-profile 1920x1080, qindex 60, Main 8-bit 4:2:0 encoder.",
                  "// 2560x1440 Main 8-bit 4:2:0, qindex 60, with prediction-only bottom HORZ.")
    staged = edit(staged, "// gets independent signed DC levels in all planes; the bottom row has 56/28\n// valid luma/chroma rows.",
                  "// gets independent signed DC levels in all planes above the bottom row.\n// The 64x32 bottom block uses its rectangular causal DC predictor.")
    return staged


def rectangular_dc(output):
    # qindex 60 gives a DC dequant value of 57. The 64x32/32x16 inverse DCT
    # includes the rectangular prescale, two DCT DC steps and row shift one.
    def residual(q, chroma):
        dq = (abs(q) * 57) // (2 if chroma else 4)
        if q < 0:
            dq = -dq
        value = (dq * 2896 + 2048) >> 12
        value = (value * 2896 + 2048) >> 12
        value = (value + 1) >> 1
        value = (value * 2896 + 2048) >> 12
        return (value + 8) >> 4

    table = []
    for chroma in (False, True):
        for negative in (False, True):
            by_residual = {}
            for magnitude in range(4096):
                q = -magnitude if negative else magnitude
                by_residual.setdefault(residual(q, chroma), magnitude)
            signs = tuple((-i if negative else i) for i in range(256))
            levels = [by_residual[sign] for sign in signs]
            assert levels[0] == 0
            assert all(residual(-level if negative else level, chroma) == sign
                       for sign, level in zip(signs, levels, strict=True))
            table.extend(levels)
    output.write_text("".join(f"{value:03x}\n" for value in table))


def add_rectangular_coefficients(staged, rom):
    staged = edit(staged, "// 2560x1440 Main 8-bit 4:2:0, qindex 60, with prediction-only bottom HORZ.",
                  "// 2560x1440 Main 8-bit 4:2:0, qindex 60, with rectangular DC bottom HORZ.")
    staged = edit(staged, "// The 64x32 bottom block uses its rectangular causal DC predictor.",
                  "// The bottom row encodes rounded source means with rectangular DC residuals.")
    staged = edit(staged, "    logic [11:0] dc_rom[0:511];",
                  f"    logic [11:0] dc_rom[0:511];\n    logic [11:0] rect_dc_rom[0:1023];\n"
                  f'    initial $readmemh("{rom}", rect_dc_rom);')
    staged = edit(staged, "            magnitude<=dc_rom[{plane!=0, abs_difference}];",
                  "            magnitude<=bottom_row ? rect_dc_rom[{plane!=0, negative_level, abs_difference}] :\n"
                  "                                   dc_rom[{plane!=0, abs_difference}];")
    staged = edit(staged, "    wire bottom_row = row == 22;\n", "")
    staged = edit(staged, "    logic [1:0] phase, plane, input_plane;", "    logic [1:0] phase, plane, input_plane;\n"
                  "    wire bottom_row = row == 22;")
    staged = edit(staged, "rounding_bias=1'b0 ? (plane==0 ? 20'd1792 : 20'd448)",
                  "rounding_bias=bottom_row ? (plane==0 ? 20'd1024 : 20'd256)")
    staged = edit(staged, "sign_total=6'(sign_top)*6'sd8 + 6'(sign_left)*6'sd8;",
                  "sign_total=6'(sign_top)*6'sd8 + 6'(sign_left)*(bottom_row ? 6'sd4 : 6'sd8);")
    staged = edit(staged, "sign_new=bottom_row || magnitude==0 ? 0", "sign_new=magnitude==0 ? 0")
    staged = edit(staged, "1:begin\n                    split=bottom_row && col!=0 ? 16253 : 1097;\n"
                  "                    symbol_index=4'(bottom_row); // bottom rectangular DC prediction\n                end",
                  "1:split=1097; // skip_txfm=0")
    staged = edit(staged, "else lower=plane==0 ? 32072 : 30096;",
                  "else if (bottom_row && plane!=0) begin alphabet=10;lower=25503;end\n"
                  "                else lower=plane==0 ? 32072 : 30096;")
    first = staged.index("            MEAN_SELECT: if(bottom_row)")
    after = staged.index("            DC_DIFFERENCE:", first)
    staged = staged[:first] + """            MEAN_SELECT: begin
                if(bottom_row) source_mean<=plane==0 ? rounded_sum[18:11] : rounded_sum[16:9];
                else source_mean<=plane==0 ? rounded_sum[19:12] : rounded_sum[17:10];
                state<=DC_DIFFERENCE;
            end
""" + staged[after:]
    return staged


def stage_test(source, telemetry=False):
    staged = source.replace("av1_dc_gop1080", "av1_dc_gop1440")
    staged = edit(staged, "1920 * 1080 * 3 / 2", "2560 * 1440 * 3 / 2")
    staged = edit(staged, "std::array<std::array<uint8_t, 3>, 510> colors;", "std::array<std::array<uint8_t, 3>, 920> colors;")
    staged = edit(staged, "        const uint64_t start = cycles;", "        uint32_t word = 0;\n        const uint64_t start = cycles;")
    staged = edit(staged, "            dut.pixel = input_index < pixels.size() ? pixels[input_index] : 0;",
                  "            if (input_index < pixels.size()) {\n"
                  "                word = 0;\n                for (unsigned lane = 0; lane < 4; ++lane)\n"
                  "                    word |= uint32_t(pixels[input_index + lane]) << (8 * lane);\n"
                  "            }\n            dut.pixel = word;")
    staged = edit(staged, "                ++input_index;", "                input_index += 4;")
    staged = edit(staged, "plane == 0 ? 1920 : 960", "plane == 0 ? 2560 : 1280")
    staged = edit(staged, "plane == 0 ? 1080 : 540", "plane == 0 ? 1440 : 720")
    staged = edit(staged, "(y / step) * 30 + x / step", "(y / step) * 40 + x / step")
    if telemetry:
        staged = edit(staged, "        uint64_t output_start = 0;",
                      "        uint64_t input_end = 0;\n        uint64_t output_start = 0;")
        staged = edit(staged, "            if (dut.pixel_valid && dut.pixel_ready)\n                input_index += 4;",
                      "            if (dut.pixel_valid && dut.pixel_ready) {\n"
                      "                input_index += 4;\n"
                      "                if (input_index == pixels.size()) input_end = cycles + 1;\n"
                      "            }")
        staged = edit(staged, '                  << " " << output_start - start << "\\n";',
                      '                  << " " << input_end - start << " " << output_start - start << "\\n";')

    return staged


def verify_reference(source, reconstruction, dc_bottom):
    expected_bytes = 0
    plane_issues = []
    with source.open("rb") as pixels, reconstruction.open("rb") as output:
        for picture in range(source.stat().st_size // FRAME_BYTES):
            for plane in range(3):
                width, height, step = (WIDTH, HEIGHT, 64) if plane == 0 else (WIDTH // 2, HEIGHT // 2, 32)
                raw = np.frombuffer(pixels.read(width * height), dtype=np.uint8).reshape(height, width)
                result = np.frombuffer(output.read(width * height), dtype=np.uint8).reshape(height, width)
                blocks = np.zeros((23, 40), dtype=np.uint8)
                for row in range(23 if dc_bottom else 22):
                    for col in range(40):
                        cell = raw[row * step:(row + 1) * step, col * step:(col + 1) * step]
                        blocks[row, col] = (int(cell.sum()) + cell.size // 2) // cell.size
                for col in range(0 if dc_bottom else 40):
                    top = int(blocks[21, col])
                    left = int(blocks[22, col - 1]) if col else 0
                    blocks[22, col] = (2 * top + left + 1) // 3 if col else top
                plane_issues.append(int(np.count_nonzero(result != blocks.repeat(step, axis=0)[:height].repeat(step, axis=1))))
                expected_bytes += width * height
    if any(plane_issues) or reconstruction.stat().st_size != expected_bytes:
        raise ValueError(f"RTL reconstructed pixels differ from the independent 1440p model: {plane_issues}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--input", type=Path, default=REPO / "build/hawkeye-codec/nv12-area-3to2/1440p.i420")
    parser.add_argument("--no-stalls", action="store_true")
    parser.add_argument("--phases", action="store_true")
    parser.add_argument("--bottom", choices=("predict", "dc"), default="predict")
    opts = parser.parse_args()
    out, source = opts.output.resolve(), opts.input.resolve()
    out.mkdir(parents=True)
    if source.stat().st_size % FRAME_BYTES or not source.stat().st_size:
        raise ValueError("The fixture must contain whole 2560x1440 I420 pictures")

    baseline = json.loads((BASE / "build-inputs.json").read_text())
    pinned = BASE / "sources" / CORE
    if digest(pinned) != baseline["built_sources"][CORE]:
        raise ValueError("Reference 1080p core changed")
    rtl = out / "av1_dc_gop1440.sv"
    core = stage_core(pinned.read_text())
    assets = []
    if opts.bottom == "dc":
        rom = out / "rect-dc-q60.hex"
        rectangular_dc(rom)
        core = add_rectangular_coefficients(core, rom)
        assets.append(rom)
    rtl.write_text(core)
    bench = out / "test_dc_gop1440.cpp"
    bench.write_text(stage_test((DONOR / "sim/av1/test_dc_gop1080.cpp").read_text(), telemetry=opts.phases))
    renderer = BASE / "sources/av1_tile_range_writer.sv"
    if digest(renderer) != baseline["built_sources"][renderer.name]:
        raise ValueError("Reference range writer changed")
    tool = Path(baseline["command"][0])
    command = [str(tool), "--assert", "--cc", "--exe", "--build", "-j", "3", "--top-module", "av1_dc_gop1440",
               "--Mdir", str(out / "obj"), "-GINPUT_BYTES=4", str(rtl), str(renderer), str(bench)]
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("w") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    capture = out / "capture.obu"
    reconstruction = out / "rtl.i420"
    replay = [str(out / "obj/Vav1_dc_gop1440"), str(source), str(capture), str(reconstruction)]
    if opts.no_stalls:
        replay.append("--no-stalls")
    with (out / "replay.log").open("w") as log:
        subprocess.run(replay, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=1200)
    verify_reference(source, reconstruction, dc_bottom=opts.bottom == "dc")
    frames = [list(map(int, row.split())) for row in (out / "replay.log").read_text().splitlines()]
    decoders = {}
    for decoder in ("libdav1d", "libaom-av1"):
        decoded = out / f"{decoder}.i420"
        with (out / f"{decoder}.log").open("w") as log:
            subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", decoder,
                            "-i", str(capture), "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo",
                            str(decoded)], check=True, stdout=log, stderr=subprocess.STDOUT)
        decoders[decoder] = digest(decoded)
        if decoders[decoder] != digest(reconstruction):
            expected = reconstruction.read_bytes()
            actual = decoded.read_bytes()
            differences = [(i, a, b) for i, (a, b) in enumerate(zip(expected, actual)) if a != b][:12]
            raise ValueError(f"{decoder} reconstruction differs: {len(actual)} bytes, first mismatches {differences}")
    with (out / "headers.log").open("w") as log:
        subprocess.run([str(FFMPEG), "-nostdin", "-v", "info", "-f", "obu", "-i", str(capture),
                        "-c", "copy", "-bsf:v", "trace_headers", "-f", "null", "-"],
                       check=True, stdout=log, stderr=subprocess.STDOUT)
    headers = (out / "headers.log").read_text()
    for field, value in (("max_frame_width_minus_1", 2559), ("max_frame_height_minus_1", 1439),
                         ("seq_level_idx[0]", 12), ("use_128x128_superblock", 0)):
        if not re.search(re.escape(field) + rf"\s+[01]+\s+= {value}\b", headers):
            raise ValueError(f"Expected 1440p sequence header field {field}={value}")
    receipt = {"scope": "Main Level 5.0 DC key/inter/inter with 64x32 bottom HORZ partition",
               "bottom": opts.bottom, "rectangular_dc_quantizer_deltas_verified": 1022 if opts.bottom == "dc" else 0,
               "geometry": [WIDTH, HEIGHT], "superblocks": [40, 23], "bottom_rows_luma_chroma": [32, 16],
               "input_word_bytes": 4, "source_sha256": digest(source), "capture_sha256": digest(capture),
               "reconstruction_sha256": digest(reconstruction), "decoders": decoders, "frames": frames,
               "random_ready_valid_stalls": not opts.no_stalls,
               "stage_sources": {str(path): digest(path) for path in (rtl, bench, renderer, *assets)},
               "build": command, "replay": replay}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
