#!/usr/bin/env python3
"""Exercise two AV1 reference banks on one physical encoder datapath."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from replay_prores import digest, replace, save_json


LUMA_BYTES = 1920 * 1080
FRAME_BYTES = LUMA_BYTES * 3 // 2


def bank_context(base):
    source = replace(base, "module av1_dc_gop1080 #(", "module av1_dc_gop1080_two_stream #(")
    source = replace(source, "    input logic clk, rst, pixel_valid,", """    input logic clk, rst, pixel_valid,
    input logic frame_start_valid, frame_stream,
    output logic frame_start_ready,
    input logic stream_reset_valid, stream_reset_id,
    output logic stream_reset_ready, byte_stream,""")
    anchor = "    logic [7:0] above_pixel[0:2][0:29], left_pixel[0:2], last_first[0:2];"
    source = replace(source, anchor, """    logic [7:0] above_pixel[0:2][0:29], left_pixel[0:2];
    logic [7:0] last_first[0:1][0:2], pending_first[0:2];
    logic [1:0] stream_phase[0:1];
    logic frame_active, active_stream;""")
    source = replace(source, "    assign pixel_ready=state==INPUT_PIXELS;", """    assign pixel_ready=!rst && frame_active && state==INPUT_PIXELS;
    assign frame_start_ready=!rst && !frame_active && state==INPUT_PIXELS &&
                             !(stream_reset_valid && stream_reset_id==frame_stream);
    assign stream_reset_ready=!rst && (!frame_active || stream_reset_id!=active_stream);
    assign byte_stream=active_stream;

    always_ff @(posedge clk) begin
        if(rst) begin
            frame_active<=0;
            active_stream<=0;
            phase<=0;
            stream_phase[0]<=0;
            stream_phase[1]<=0;
        end else begin
            if(stream_reset_valid && stream_reset_ready) stream_phase[stream_reset_id]<=0;
            if(frame_start_valid && frame_start_ready) begin
                frame_active<=1;
                active_stream<=frame_stream;
                phase<=stream_phase[frame_stream];
            end
            if(state==NEXT_PLANE && block_index==0) pending_first[plane]<=reconstructed;
            if(byte_valid && byte_ready && byte_last) begin
                frame_active<=0;
                stream_phase[active_stream]<=phase==2 ? 0 : phase+1'b1;
                for(int p=0;p<3;p++) last_first[active_stream][p]<=pending_first[p];
            end
        end
    end""")
    source = replace(source, "state<=INPUT_PIXELS;phase<=0;plane<=0;input_plane<=0;x<=0;y<=0;",
                     "state<=INPUT_PIXELS;plane<=0;input_plane<=0;x<=0;y<=0;")
    source = replace(source, "INPUT_PIXELS:if(pixel_valid) begin", "INPUT_PIXELS:if(pixel_valid && pixel_ready) begin")
    source = replace(source, "last_predictor<=last_first[plane];", "last_predictor<=last_first[active_stream][plane];")
    source = replace(source, "                if(block_index==0)last_first[plane]<=reconstructed;\n", "")
    return replace(source, "phase<=phase==2 ? 0 : phase+1'b1;state<=INPUT_PIXELS;", "state<=INPUT_PIXELS;")


def bank_context_with_publication(base):
    source = bank_context(base)
    source = replace(source, "    output logic stream_reset_ready, byte_stream,", """    output logic stream_reset_ready, byte_stream,
    input logic frame_publish_valid, frame_publish_ok, frame_abort,
    output logic frame_publish_ready,""")
    source = replace(source, "    logic frame_active, active_stream;",
                     "    logic frame_active, active_stream, waiting_for_publish, datapath_reset;")
    source = replace(source, "    assign pixel_ready=!rst && frame_active && state==INPUT_PIXELS;", """    assign datapath_reset=rst || (frame_abort && frame_active);
    assign pixel_ready=!datapath_reset && frame_active && !waiting_for_publish && state==INPUT_PIXELS;
    assign frame_publish_ready=!datapath_reset && frame_active && waiting_for_publish;""")
    source = replace(source, "        .clk,.rst,.in_valid(token_valid)", "        .clk,.rst(datapath_reset),.in_valid(token_valid)")
    source = replace(source, "        if(rst) begin\n            state<=INPUT_PIXELS;",
                     "        if(datapath_reset) begin\n            state<=INPUT_PIXELS;")
    source = replace(source, "            frame_active<=0;\n            active_stream<=0;",
                     "            frame_active<=0;\n            waiting_for_publish<=0;\n            active_stream<=0;")
    return replace(source, """            if(byte_valid && byte_ready && byte_last) begin
                frame_active<=0;
                stream_phase[active_stream]<=phase==2 ? 0 : phase+1'b1;
                for(int p=0;p<3;p++) last_first[active_stream][p]<=pending_first[p];
            end""", """            if(byte_valid && byte_ready && byte_last) waiting_for_publish<=1;
            if(frame_publish_valid && frame_publish_ready) begin
                frame_active<=0;
                waiting_for_publish<=0;
                if(frame_publish_ok) begin
                    stream_phase[active_stream]<=phase==2 ? 0 : phase+1'b1;
                    for(int p=0;p<3;p++) last_first[active_stream][p]<=pending_first[p];
                end
            end
            if(frame_abort && frame_active) begin
                frame_active<=0;
                waiting_for_publish<=0;
            end""")


def normalize(source, target, input_format):
    with source.open("rb") as fixture, target.open("wb") as out:
        if input_format == "i420":
            shutil.copyfileobj(fixture, out)
        else:
            while picture := fixture.read(FRAME_BYTES):
                out.write(picture[:LUMA_BYTES])
                out.write(picture[LUMA_BYTES::2])
                out.write(picture[LUMA_BYTES + 1::2])


def check_decode(ffmpeg, output, expected, prefix):
    hashes = {}
    for backend in ("libdav1d", "libaom-av1"):
        raw = prefix.with_name(f"{prefix.name}-{backend}.i420")
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", backend, "-i", output,
                        "-pix_fmt", "yuv420p", "-f", "rawvideo", raw], check=True)
        if raw.read_bytes() != expected:
            raise ValueError(f"{backend} reconstructed a different {prefix.name} output")
        hashes[backend] = digest(raw)
    return hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("input_a", type=Path)
    parser.add_argument("input_b", type=Path)
    parser.add_argument("--input-format", choices=("i420", "nv12"), default="nv12")
    parser.add_argument("--donor", type=Path, required=True)
    parser.add_argument("--wide-build", type=Path, required=True)
    parser.add_argument("--verilator", type=Path, required=True)
    parser.add_argument("--ffmpeg", type=Path, required=True)
    parser.add_argument("--input-bytes", type=int, choices=(2, 4), default=4)
    args = parser.parse_args()
    out, a, b, donor, wide, verilator, ffmpeg = (p.resolve() for p in (
        args.out, args.input_a, args.input_b, args.donor, args.wide_build, args.verilator, args.ffmpeg))
    size = a.stat().st_size
    if size != b.stat().st_size or size < 3 * FRAME_BYTES or size % FRAME_BYTES or digest(a) == digest(b):
        parser.error("Choose distinct equal-length inputs of at least three whole 1080p 4:2:0 pictures")
    out.mkdir(parents=True)
    inputs = [out / f"stream-{label}.i420" for label in ("A", "B")]
    for source, target in zip((a, b), inputs, strict=True):
        normalize(source, target, args.input_format)
    reset_input = out / "stream-B-after-reset.i420"
    with inputs[1].open("rb") as original, reset_input.open("wb") as remainder:
        original.seek(2 * FRAME_BYTES)
        shutil.copyfileobj(original, remainder)

    sources = wide / "sources"
    base = sources / "av1_dc_gop1080.sv"
    tile = sources / "av1_tile_range_writer.sv"
    pins = json.loads((wide / "build-inputs.json").read_text())["built_sources"]
    if any(pins[path.name] != digest(path) for path in (base, tile)):
        raise ValueError("The four-byte AV1 implementation changed since its baseline build")
    banked = out / "av1_dc_gop1080_two_stream.sv"
    banked.write_text(bank_context(base.read_text()))
    name = "av1_dc_gop1080_two_stream"
    obj = out / "obj"
    harness = Path(__file__).resolve().with_name("av1_context_tb.cpp")
    build = [verilator, "--assert", "--cc", "--exe", "--build", "-j", "1", "--Mdir", obj, "--top-module", name,
             f"-GINPUT_BYTES={args.input_bytes}", "-CFLAGS", f"-DAV1_INPUT_BYTES={args.input_bytes}", banked, tile, harness]
    env = dict(os.environ)
    share = verilator.parents[1] / "share/verilator"
    if share.is_dir():
        env.setdefault("VERILATOR_ROOT", str(share))
        env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    commands = [build]
    with (out / "build.log").open("wb") as log:
        subprocess.run(build, stdout=log, stderr=subprocess.STDOUT, env=env, check=True)

    def isolated(item):
        label, source = item
        ref = out / label
        command = [sys.executable, "-B", donor / "sim/av1/verify_dc_gop1080.py", ref, "--fixture", "raw",
                   "--input", source, "--verilator", verilator, "--ffmpeg", ffmpeg]
        with (out / f"{label}.log").open("wb") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=900)
        return command, (ref / "hardware.obu").read_bytes(), (ref / "reconstruction.i420").read_bytes(), \
            json.loads((ref / "result.json").read_text())

    with ThreadPoolExecutor(max_workers=3) as pool:
        reference = list(pool.map(isolated, zip(("A-isolated", "B-isolated", "B-reset-isolated"),
                                                (*inputs, reset_input), strict=True)))
    commands.extend(item[0] for item in reference)
    _, a_expected, a_recon, _ = reference[0]
    _, b_expected, b_recon, b_receipt = reference[1]
    _, b_after_reset, b_recon_after_reset, _ = reference[2]
    b_prefix = sum(row[1] for row in b_receipt["frame_id_bytes_cycles_to_last_cycles_to_first"][:2])
    out_receipts = {}
    for mode in ("normal", "reset"):
        case = out / mode
        case.mkdir()
        streams = [case / f"{name}.obu" for name in ("A", "B")]
        command = [obj / f"V{name}", *inputs, *streams, mode]
        commands.append(command)
        trace = case / "trace.tsv"
        with trace.open("wb") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=600)
        expected = (a_expected, b_expected if mode == "normal" else b_expected[:b_prefix] + b_after_reset)
        recon = (a_recon, b_recon if mode == "normal" else b_recon[:2 * FRAME_BYTES] + b_recon_after_reset)
        for stream, oracle in zip(streams, expected, strict=True):
            if stream.read_bytes() != oracle:
                raise ValueError(f"Interleaving corrupted {stream.stem}'s isolated output in the {mode} trial")
        rows = [line.split("\t") for line in trace.read_text().splitlines()]
        frames = [dict(zip(("stream", "sequence", "start_cycle", "last_byte_cycle", "bytes"),
                           map(int, row[1:]), strict=True)) for row in rows if row[0] == "frame"]
        resets = [dict(zip(("reset_stream", "active_stream", "cycle"), map(int, row[1:]), strict=True))
                  for row in rows if row[0] == "reset"]
        picture_count = size // FRAME_BYTES
        expected_order = [(stream, seq) for seq in range(picture_count) for stream in range(2)]
        if [(frame["stream"], frame["sequence"]) for frame in frames] != expected_order or len(resets) != (mode == "reset"):
            raise ValueError(f"Missing or out-of-order frame/reset event in the {mode} trial")
        elapsed = frames[-1]["last_byte_cycle"] - frames[0]["start_cycle"]
        worst = max(frame["last_byte_cycle"] - frame["start_cycle"] for frame in frames)
        out_receipts[mode] = {"capture_sha256": {stream.stem: digest(stream) for stream in streams},
                              "decoder_hashes": {path.stem: check_decode(ffmpeg, path, truth, case / path.stem)
                                                 for path, truth in zip(streams, recon, strict=True)},
                              "frames": frames, "local_resets": resets, "elapsed_cycles": elapsed,
                              "worst_start_to_last_byte_cycles": worst,
                              "aggregate_pictures_per_second_at_modeled_100MHz": 1e8 * len(frames) / elapsed}
    save_json(out / "result.json", {"scope": "A single AV1 DC datapath with two phase and LAST banks, direct HD feed",
                                   "input_bytes_per_cycle": args.input_bytes, "rtl_sha256": digest(banked),
                                   "wide_source_sha256": digest(base), "source_sha256": [digest(path) for path in (a, b)],
                                   "runs": out_receipts, "commands": [list(map(str, command)) for command in commands]})


if __name__ == "__main__":
    main()
