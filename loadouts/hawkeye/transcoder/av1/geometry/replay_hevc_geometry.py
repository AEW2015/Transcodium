#!/usr/bin/env python3
"""Join the verified restricted HEVC/AVC decoders and AV1 surface paths."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zlib import crc32

import numpy as np

from replay_av1_1440 import BASE, DONOR, FFMPEG, HERE, REPO, digest, edit

TRANSCODER = REPO / "transcoder"
CODEC = TRANSCODER / "codec"
GEOMETRY = CODEC / "geometry"
BUILD = REPO / "build/hawkeye-codec"
sys.path.insert(0, str(CODEC / "joined"))
from replay_prores_pcm import codec_model_clock

RAW_UHD = BUILD / "joined-hevc-hevc-125-48m-15/input-uhd.i420"
HEVC_CASE = DONOR / "work/platform/ddr-gate2b-full-spatial"
FRONT_RECEIPT = BUILD / "joined-hevc-avc-125-48m/result.json"
AVC_CASE = BUILD / "avc-pcm-1440p-r1"


def normalize(out, uhd, frame_count):
    manifest = json.loads((HEVC_CASE / "manifest.json").read_text())
    pictures = manifest["frames"][:frame_count]
    compressed = HEVC_CASE / "input.hevc"
    if digest(compressed) != manifest["input_hevc_sha256"]:
        raise ValueError("Pinned HEVC input changed")
    raw = out / "reference-input.i420"
    with RAW_UHD.open("rb") as source, raw.open("wb") as result:
        for index, picture in enumerate(pictures):
            frame = source.read(3840 * 2160 * 3 // 2)
            if crc32(frame) != picture["decoded_uhd_crc32"]:
                raise ValueError(f"Independent UHD reference CRC changed for input {index}")
            if uhd:
                result.write(frame)
                continue
            offset = 0
            for width, height in ((3840, 2160), (1920, 1080), (1920, 1080)):
                plane = np.frombuffer(frame, dtype=np.uint8, count=width * height, offset=offset)
                src = plane.reshape((height, width)).astype(np.uint16)
                horizontal = np.empty((height, width * 2 // 3), dtype=np.uint16)
                horizontal[:, 0::2] = 2 * src[:, 0::3] + src[:, 1::3]
                horizontal[:, 1::2] = src[:, 1::3] + 2 * src[:, 2::3]
                scaled = np.empty((height * 2 // 3, width * 2 // 3), dtype=np.uint8)
                scaled[0::2, :] = (2 * horizontal[0::3, :] + horizontal[1::3, :] + 4) // 9
                scaled[1::2, :] = (horizontal[1::3, :] + 2 * horizontal[2::3, :] + 4) // 9
                result.write(scaled.tobytes())
                offset += width * height
    return compressed, pictures, raw


def avc_reference():
    receipt = json.loads((AVC_CASE / "result.json").read_text())
    compressed = AVC_CASE / "capture.h264"
    raw = AVC_CASE / "decoded.i420"
    if digest(compressed) != receipt["elementary_sha256"] or digest(raw) != receipt["independent_decoded_sha256"]:
        raise ValueError("Pinned native AVC input or stock reconstruction changed")
    pictures = []
    frame_bytes = 2560 * 1440 * 3 // 2
    with raw.open("rb") as src:
        for frame in receipt["frames"]:
            samples = src.read(frame_bytes)
            if len(samples) != frame_bytes:
                raise ValueError("Short stock AVC reconstruction")
            pictures.append({"bytes": frame["bytes"], "committed_slot": 0, "decoded_crc32": crc32(samples)})
    return compressed, pictures, raw


def oracle_reference(out, uhd, avc, frame_count):
    compressed, pictures, raw = avc_reference() if avc else normalize(out, uhd, frame_count)
    reference = out / "standalone-encoder"
    script = HERE / ("replay_av1_uhd.py" if uhd else "replay_av1_1440.py")
    command = [sys.executable, "-B", str(script), str(reference), "--input", str(raw)]
    if not uhd:
        command.extend(("--bottom", "dc", "--no-stalls"))
    with (out / "oracle.log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1200)
    receipt = json.loads((reference / "result.json").read_text())
    cases = out / "cases.txt"
    access_ptr = 0
    if uhd:
        lengths = [line["encoded_bytes"] for line in receipt["continuous"]["pictures"]]
        capture = reference / "continuous.obu"
    else:
        lengths = [line[1] for line in receipt["frames"]]
        capture = reference / "capture.obu"
    with cases.open("w") as file:
        for index, (picture, size) in enumerate(zip(pictures, lengths, strict=True)):
            prefix = "avc" if avc else "hevc"
            key = "decoded_crc32" if avc else "decoded_uhd_crc32"
            print(f"{prefix}_{index}", compressed, access_ptr, picture["bytes"], picture["committed_slot"],
                  picture[key], size, file=file)
            access_ptr += picture["bytes"]
    return cases, capture, receipt


def bundled_oracle(out, manifest_path, geometry):
    manifest = json.loads(manifest_path.read_text())
    bundle = manifest_path.parent
    compressed = bundle / "input.hevc"
    reference = manifest["av1"][geometry]
    capture = Path(reference["obu_path"])
    if digest(compressed) != manifest["input_hevc_sha256"] or digest(capture) != reference["obu_sha256"]:
        raise ValueError("The HEVC bundle or its AV1 golden changed")
    cases = out / "cases.txt"
    with cases.open("w") as file:
        for picture, size in zip(manifest["frames"], reference["packet_sizes"], strict=True):
            print(f"hevc_{picture['sequence']}", compressed, picture["offset"], picture["bytes"],
                  picture["committed_slot"], picture["decoded_uhd_crc32"], size, file=file)
    return cases, capture, {"decoders": reference["stock_decoders"]}, len(manifest["frames"])


def bench_source(source, period_ps, fault_test, read_fault_test, avc):
    source = edit(source, "constexpr uint64_t DdrCapacity = 0x04000000;",
                  "constexpr uint64_t DdrCapacity = 0x03000000;")
    source = edit(source, "ReferenceBase * (frame.committed_slot + 1)",
                  "ReferenceBase * (frame.committed_slot + 1) + 4096")
    source = edit(source, "frames.size() == 6 || frames.size() == 15, \"expected a six- or fifteen-picture HEVC replay\"",
                  "frames.size() != 0 && frames.size() % 3 == 0, \"expected complete three-picture GOPs\"")
    if avc:
        source = edit(source, "unsigned ReferenceSize = 3840 * 2160 * 3 / 2;",
                      "unsigned ReferenceSize = 2560 * 1440 * 3 / 2;")
        source = edit(source, "decoded HEVC reference differs", "decoded AVC reference differs")
    source = edit(source, "    if (frames.size() == 6) {\n        simulation.run(frames.front(), 8, false, true, capture);\n"
                  "        simulation.run(frames.front(), 9, true, true, capture);\n    }",
                  ("    simulation.fail_output_and_reset(frames.front(), 8, false);\n" if fault_test else "") +
                  ("    simulation.fail_output_and_reset(frames.front(), 10, true);\n" if read_fault_test else ""))
    source = edit(source, "        const uint64_t arrival = codec_cycles;",
                  "        first_geometry_ar = 0;\n        last_geometry_input = 0;\n        first_geometry_byte = 0;\n"
                  "        const uint64_t arrival = codec_cycles;")
    source = edit(source, '                  << " elapsed_codec_cycles=" << completion - arrival',
                  '''                  << " decode_to_first_surface_read_cycles=" << first_geometry_ar - arrival
                  << " surface_read_to_last_pixel_cycles=" << last_geometry_input - first_geometry_ar
                  << " encode_after_input_cycles=" << first_geometry_byte - last_geometry_input
                  << " encode_output_to_fence_cycles=" << completion - first_geometry_byte
                  << " elapsed_codec_cycles=" << completion - arrival''')
    source = edit(source, "    uint64_t memory_cycles = 0, codec_cycles = 0, read_beats = 0, write_beats = 0;",
                  "    uint64_t memory_cycles = 0, codec_cycles = 0, read_beats = 0, write_beats = 0;\n"
                  "    uint64_t first_geometry_ar = 0, last_geometry_input = 0, first_geometry_byte = 0;\n"
                  "    bool fail_next_output_write = false, fail_next_surface_read = false;\n"
                  "    unsigned pending_when_read_failed = 0;")
    source = edit(source, "    unsigned id;\n    uint64_t at;\n};", "    unsigned id;\n    uint64_t at;\n    unsigned response;\n};")
    source = edit(source, "        if (dut.bvalid) dut.bid = replies.front().id;",
                  "        if (dut.bvalid) {\n            dut.bid = replies.front().id;\n"
                  "            dut.injected_bresp = replies.front().response;\n        }")
    source = edit(source, "            replies.push_back({aw->id, memory_cycles + 16});",
                  "            const bool fail_write = fail_next_output_write && aw->id == 3;\n"
                  "            if (fail_write) fail_next_output_write = false;\n"
                  "            replies.push_back({aw->id, memory_cycles + 16, fail_write ? 2u : 0u});")
    source = edit(source, "        if (dut.arvalid && dut.arready)\n            reads.push_back(",
                  "        if (dut.arvalid && dut.arready && dut.arid == 2 && !first_geometry_ar)\n"
                  "            first_geometry_ar = codec_cycles;\n"
                  "        if (dut.arvalid && dut.arready)\n            reads.push_back(")
    source = edit(source, "            dut.rid = read.id;",
                  "            dut.rid = read.id;\n"
                  "            dut.injected_rresp = fail_next_surface_read && read.id == 2 ? 2 : 0;")
    source = edit(source, "        if (dut.rvalid && dut.rready) {",
                  "        if (dut.rvalid && dut.rready) {\n"
                  "            if (dut.injected_rresp) {\n"
                  "                fail_next_surface_read = false;\n"
                  "                pending_when_read_failed = reads.size();\n"
                  "            }")
    source = edit(source, "        dut.reset = 1;\n        for (unsigned tick",
                  "        dut.reset = 0;\n        dut.eval();\n        dut.reset = 1;\n        dut.eval();\n"
                  "        for (unsigned tick")
    source = edit(source, "    void memory_edge() {", """    void memory_edge() {
        if (dut.reset) {
            dut.awready = dut.wready = dut.arready = dut.rvalid = dut.bvalid = 0;
            dut.memory_clk = 1;
            dut.eval();
            dut.memory_clk = 0;
            dut.eval();
            ++memory_cycles;
            return;
        }""")
    source = edit(source, "#include <optional>", "#include <optional>\n#include <sstream>")
    source = edit(source, "private:\n    Vprores_lane_sim dut;", """    void fail_output_and_reset(const Picture& frame, unsigned sequence, bool read_fault) {
        fail_next_output_write = !read_fault;
        fail_next_surface_read = read_fault;
        pending_when_read_failed = 0;
        std::copy(frame.compressed.begin(), frame.compressed.end(), ddr.begin());
        submit(frame, sequence, false, false);
        wait_for([this] { return dut.result_valid; }, "injected AV1 surface access error");
        check(!fail_next_surface_read && !fail_next_output_write && dut.result_sequence == sequence &&
              dut.status == (read_fault ? 0xa1 : 0xa2) &&
              dut.recovery_required && !dut.output_length && !dut.keyframe,
              "failed geometry job advanced its public lease");
        check(!read_fault || pending_when_read_failed > 1, "read fault did not exercise queued bursts");
        check(reads.empty() && replies.empty() && !aw && !w,
              "output error escaped with outstanding DDR transactions");
        step();
        check(dut.recovery_required && !dut.quiesced && !dut.command_ready,
              "failed AV1 write admitted a job with stale GOP state");
        dut.reset = 1;
        dut.eval();
        for (unsigned tick = 0; tick < 8; ++tick) step();
        dut.reset = 0;
        wait_for([this] { return dut.quiesced; }, "reset after AV1 write failure");
        std::ostringstream retry;
        run(frame, sequence + 1, false, true, retry);
        check(retry.str().size() == frame.expected.size(), "recovery keyframe missing");
        std::cout << (read_fault ? "GEOMETRY_AV1_R_FAULT_PASS" : "GEOMETRY_AV1_B_FAULT_PASS")
                  << " next_admission_blocked=1 retry_keyframe_exact=1 pending_reads_at_fault="
                  << pending_when_read_failed << '\\n';
    }

private:
    Vprores_lane_sim dut;""")
    source = codec_model_clock(source, period_ps)
    return edit(source, "        while (memory_cycles * MemoryPeriod <= rise) memory_edge();\n        dut.clk = 1;",
                "        while (memory_cycles * MemoryPeriod <= rise) memory_edge();\n"
                "        if (dut.geometry_input_complete) last_geometry_input = codec_cycles;\n"
                "        if (dut.geometry_byte_accepted && !first_geometry_byte) first_geometry_byte = codec_cycles;\n"
                "        dut.clk = 1;")


def widen_input(source):
    source = edit(source, "INPUT_BYTES inside {1,2,4}", "INPUT_BYTES inside {1,2,4,8}")
    return edit(source, "    if (INPUT_BYTES==4) begin : quad_sum", """    if (INPUT_BYTES==8) begin : octet_sum
        wire [8:0] pair0 = {1'b0,pixel[7:0]} + {1'b0,pixel[15:8]};
        wire [8:0] pair1 = {1'b0,pixel[23:16]} + {1'b0,pixel[31:24]};
        wire [8:0] pair2 = {1'b0,pixel[39:32]} + {1'b0,pixel[47:40]};
        wire [8:0] pair3 = {1'b0,pixel[55:48]} + {1'b0,pixel[63:56]};
        wire [9:0] low_sum = {1'b0,pair0} + {1'b0,pair1};
        wire [9:0] high_sum = {1'b0,pair2} + {1'b0,pair3};
        wire [10:0] sample_sum = {1'b0,low_sum} + {1'b0,high_sum};
        assign chunk_sum = line_sum + 14'(sample_sum);
    end else if (INPUT_BYTES==4) begin : quad_sum""")


def build(out, uhd, period_ps, fault_test, read_fault_test, read_window, avc, overlap, overlap_bands, pixel_bytes, jobs=3):
    front = json.loads(FRONT_RECEIPT.read_text())
    platform_sources = [Path(path) for path in front["sources"] if "/pcie-es-uhd-ddr-staged-native/codec/" in path]
    front_generated = FRONT_RECEIPT.parent / "sources"
    known = [*platform_sources, front_generated / "codec_ddr_packet_stager.sv", front_generated / "hevc_memory_uhd.sv",
             CODEC / "joined/hevc_decode_surface_core.sv"]
    for item in known:
        if digest(item) != front["sources"][str(item)]:
            raise ValueError(f"Qualified HEVC source changed: {item}")
    baseline = json.loads((BASE / "build-inputs.json").read_text())
    dependencies = [BASE / "sources" / name for name in (
        "av1_tile_range_writer.sv", "prores_av1_egress_writer.sv", "surface_axi_clock_bridge.sv",
        "native_stream_async_fifo.sv", "bank2b_axi_owner.sv", "altera_reset_synchronizer.v",
        "altera_std_synchronizer_nocut.v",
    )]
    for item in dependencies:
        if digest(item) != baseline["built_sources"][item.name]:
            raise ValueError(f"Qualified geometry dependency changed: {item}")
    pure = BUILD / ("av1-dc-uhd" if uhd else "av1-dc-1440-rect")
    encoder = pure / ("av1_dc_gop2160.sv" if uhd else "av1_dc_gop1440.sv")
    pure_receipt = json.loads((pure / "result.json").read_text())
    expected_sources = pure_receipt["source_files" if uhd else "stage_sources"]
    geometry_sources = out / "geometry-snapshot"
    geometry_sources.mkdir()
    geometry_paths = []
    include_paths = []
    if not uhd:
        include_paths.append(pure / "rect-dc-q60.hex")
    for path in (encoder, *include_paths):
        if digest(path) != expected_sources[str(path)]:
            raise ValueError(f"Qualified AV1 input changed: {path}")
    if pixel_bytes == 8:
        wide_encoder = geometry_sources / encoder.name
        wide_encoder.write_text(widen_input(encoder.read_text()))
        encoder = wide_encoder
    local_sources = [GEOMETRY / name for name in ("hevc_geometry_persona_lane.sv", "surface_av1_1440.sv",
                    "linear_surface_stream.sv", "linear_surface_stream_ahead.sv", "nv12_area_3to2.sv")]
    if avc:
        local_sources.extend((CODEC / "joined/avc_pcm_nv12_packet.sv", CODEC / "avc_intra_pcm_decode1080.sv"))
        headers = AVC_CASE / "avc_intra_pcm_headers.svh"
        if digest(headers) != json.loads((AVC_CASE / "result.json").read_text())["generated_headers_sha256"]:
            raise ValueError("Pinned native AVC headers changed")
        staged_headers = geometry_sources / headers.name
        staged_headers.write_bytes(headers.read_bytes())
        include_paths.append(staged_headers)
    for path in local_sources:
        staged = geometry_sources / path.name
        staged.write_bytes(path.read_bytes())
        geometry_paths.append(staged)
    sources = [TRANSCODER / "hawkeye_frame_pkg.sv", TRANSCODER / "codec_lane_control.sv",
               *dependencies, *([] if avc else known), encoder, *geometry_paths]
    module = "hevc_geometry_persona_lane"
    if overlap:
        for name in ("geometry_axi_arbiter.sv", "hevc_av1_overlap_control.sv"):
            staged = geometry_sources / name
            staged.write_bytes((GEOMETRY / name).read_bytes())
            sources.append(staged)
        module = "hevc_av1_overlap_lane"
        shell = geometry_paths[0].read_text().split("    localparam logic", 1)[0]
        module_rtl = shell.replace("module hevc_geometry_persona_lane", f"module {module}", 1)
        module_rtl += (GEOMETRY / "hevc_av1_overlap_datapath.inc").read_text()
        staged = geometry_sources / f"{module}.sv"
        staged.write_text(module_rtl)
        sources.append(staged)
    top = out / "prores_lane_sim.sv"
    top_rtl = (TRANSCODER / "av1/prores_lane_sim.sv").read_text()
    top_rtl = edit(top_rtl, "    output logic [7:0] status,", """    output logic [7:0] status,
    input logic [1:0] injected_bresp, injected_rresp,
    output logic geometry_input_complete, geometry_byte_accepted,""")
    top_rtl = edit(top_rtl, "    hevc_av1_persona_lane #(.DDR_BASE(DDR_BASE)) lane (",
                   f"    {module} #(.DDR_BASE(DDR_BASE), .NATIVE_UHD(1'b{int(uhd)}),\n"
                   f"                                 .INPUT_AVC(1'b{int(avc)}), .READ_WINDOW({read_window}),\n"
                   f"                                 .AVC_OVERLAP_BANDS(1'b{int(overlap_bands)}), .PIXEL_BYTES({pixel_bytes})) lane (")
    top_rtl = edit(top_rtl, ".bvalid, .bready, .bresp(2'd0), .bid", ".bvalid, .bready, .bresp(injected_bresp), .bid")
    top_rtl = edit(top_rtl, ".rlast, .rresp(2'd0), .rid", ".rlast, .rresp(injected_rresp), .rid")
    top_rtl = edit(top_rtl, "endmodule", """    assign geometry_input_complete = lane.geom_input_complete;
    assign geometry_byte_accepted = lane.surface.byte_valid && lane.surface.byte_ready;
endmodule""")
    if overlap:
        top_rtl = edit(top_rtl, "    output logic geometry_input_complete, geometry_byte_accepted,",
                       "    output logic geometry_input_complete, geometry_byte_accepted,\n"
                       "    output logic decoded_done, decoded_start, decoded_bank, encoder_start,\n"
                       "    output logic [7:0] decoded_status,")
        top_rtl = edit(top_rtl, "use_wrong_address ? DDR_BASE + 64'd32 : DDR_BASE, DDR_BASE + 64'hb40000,",
                       "DDR_BASE + (sequence_id[0] ? 64'h10000 : 64'd0) + (use_wrong_address ? 64'd32 : 64'd0),\n"
                       "        DDR_BASE + (sequence_id[0] ? 64'hb50000 : 64'hb40000),")
        top_rtl = edit(top_rtl, "endmodule", """    assign decoded_done = lane.decoder_done;
    assign decoded_start = lane.decoder_start;
    assign decoded_bank = lane.committed_bank;
    assign decoded_status = lane.decoder_status;
    assign encoder_start = lane.encoder_start;
endmodule""")
    top.write_text(top_rtl)
    bench = out / "prores_lane_sim.cpp"
    driver = bench_source((TRANSCODER / "av1/prores_lane_sim.cpp").read_text(),
                          period_ps, fault_test, read_fault_test, avc)
    if overlap:
        helper = (HERE / "hevc_overlap_bench.inc").read_text()
        driver = edit(driver, "private:\n    Vprores_lane_sim dut;", helper + "\nprivate:\n    Vprores_lane_sim dut;")
        start = driver.index("    Test simulation;")
        end = driver.index('    std::cout << "CODEC_PERSONA_LANE: PASS', start)
        pace_32 = round(1_000_000_000_000 / 32 / period_ps)
        body = f"    Test simulation;\n    simulation.pace(frames, {pace_32}, capture);\n"
        if fault_test:
            body += "    simulation.fail_overlapping_output(frames[0], frames[1]);\n"
        driver = driver[:start] + body + driver[end:]
    bench.write_text(driver)
    sources.extend((top, bench))
    tool = Path(baseline["command"][0])
    command = [str(tool), "--assert", "--cc", "--exe", "--build", "-j", str(jobs), "-Wno-TIMESCALEMOD",
               "--top-module", "prores_lane_sim",
               "--Mdir", str(out / "obj"), "-DHAWKEYE_TEST_HEVC", "-CFLAGS", "-DHAWKEYE_TEST_HEVC",
               f"-I{platform_sources[0].parent}", f"-I{geometry_sources}", *map(str, sources)]
    env = os.environ.copy()
    env.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    env.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    with (out / "build.log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env, check=True)
    return command, {str(path): digest(path) for path in (*sources, *include_paths)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--geometry", choices=("1440p", "uhd"), required=True)
    parser.add_argument("--input-codec", choices=("hevc", "avc"), default="hevc")
    parser.add_argument("--period-ps", type=int, choices=(8000, 10000), default=8000)
    parser.add_argument("--read-window", type=int, choices=(1, 2, 4), default=1)
    parser.add_argument("--b-fault", action="store_true")
    parser.add_argument("--r-fault", action="store_true")
    parser.add_argument("--overlap", action="store_true")
    parser.add_argument("--overlap-bands", action="store_true")
    parser.add_argument("--pixel-bytes", type=int, choices=(4, 8), default=4)
    parser.add_argument("--frames", type=int, choices=(6, 15), default=6)
    parser.add_argument("--hevc-bundle", type=Path, help="verified extended HEVC/AV1 manifest")
    parser.add_argument("--jobs", type=int, default=3, help="Verilator build parallelism")
    args = parser.parse_args()
    avc = args.input_codec == "avc"
    if avc and args.geometry != "1440p":
        parser.error("The AVC input fixture is native 1440p")
    if args.r_fault and args.read_window == 1:
        parser.error("--r-fault exercises draining multiple accepted bursts, so choose --read-window 2 or 4")
    if args.overlap and (avc or args.r_fault):
        parser.error("The paced overlap benchmark requires HEVC and uses its own optional B-response fault")
    if args.overlap_bands and not avc:
        parser.error("The band overlap option applies to native AVC input")
    if args.frames != 6 and not args.overlap:
        parser.error("The extended HEVC fixture is supported by the paced overlap benchmark")
    if args.hevc_bundle and avc:
        parser.error("A HEVC bundle requires HEVC input")
    if args.jobs < 1:
        parser.error("Verilator build parallelism must be positive")
    out = args.output.resolve()
    out.mkdir(parents=True)
    uhd = args.geometry == "uhd"
    if args.hevc_bundle:
        cases, oracle, reference, frame_count = bundled_oracle(out, args.hevc_bundle.resolve(), args.geometry)
    else:
        frame_count = args.frames
        cases, oracle, reference = oracle_reference(out, uhd, avc, frame_count)
    command, sources = build(out, uhd, args.period_ps, args.b_fault, args.r_fault, args.read_window,
                             avc, args.overlap, args.overlap_bands, args.pixel_bytes, args.jobs)
    capture = out / "capture.obu"
    replay = [str(out / "obj/Vprores_lane_sim"), str(cases), str(oracle), str(capture)]
    trace = out / "replay.log"
    with trace.open("w") as log:
        subprocess.run(replay, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1200)
    expected = oracle.read_bytes()
    if args.overlap:
        expected *= 2
    if capture.read_bytes() != expected:
        raise ValueError("The joined AV1 stream differs from the standalone encoder oracle")
    decoders = {}
    for decoder in ("libdav1d", "libaom-av1"):
        raw = out / f"{decoder}.i420"
        subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-f", "obu", "-c:v", decoder,
                        "-i", str(capture), "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", str(raw)],
                       check=True)
        decoders[decoder] = digest(raw)
    if args.overlap:
        for decoder, decoded in decoders.items():
            stock = oracle.parent / f"{decoder}.i420"
            data = stock.read_bytes()
            hashed = sha256(data)
            hashed.update(data)
            if hashed.hexdigest() != decoded:
                raise ValueError(f"Repeated joined AV1 decode changed for {decoder}")
    elif decoders != reference["decoders"]:
        raise ValueError("The joined AV1 decode changed")
    lines = trace.read_text().splitlines()
    frames = [{key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)} for line in lines
              if line.startswith(args.input_codec + "_") and "elapsed_codec_cycles=" in line]
    fault_markers = [line for line in lines if "GEOMETRY_AV1_" in line and "_FAULT_PASS" in line]
    faults = int(args.b_fault) + int(args.r_fault)
    overlap_metrics = {}
    if args.overlap:
        frames = [{key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)} for line in lines
                  if line.startswith("picture=")]
        if len(frames) != 2 * frame_count:
            raise ValueError("Paced overlap accounting is incomplete")
        marker = next(line for line in lines if line.startswith("GEOMETRY_OVERLAP_PASS"))
        fault_markers = [line for line in lines if line.startswith("GEOMETRY_OVERLAP_B_FAULT_PASS")]
        if len(fault_markers) != faults:
            raise ValueError("Paced overlap fault accounting is incomplete")
        latencies = [(frame["fence"] - frame["arrival"]) * args.period_ps / 1e9 for frame in frames]
        gaps = [(right["fence"] - left["fence"]) * args.period_ps / 1e9
                for left, right in zip(frames, frames[1:])]
        overlap_metrics = {"paced_rate_hz": 32, "overlap": marker,
                           "first_to_last_output_fps": (len(gaps) * 1000) / sum(gaps),
                           "max_output_gap_ms": max(gaps), "max_arrival_to_fence_ms": max(latencies),
                           "playout_deadline_ms": 50, "deadline_misses": sum(value > 50 for value in latencies),
                           "output_hold_ms": ((frames[1]["arrival"] - frames[0]["arrival"]) * 16 // 312) * args.period_ps / 1e9}
    elif len(frames) != frame_count + faults or len(fault_markers) != faults:
        raise ValueError("Joined geometry test accounting is incomplete")
    receipt = {"scope": "Restricted compressed input to fenced AV1 over actual RTL and modeled DDR",
               "input_codec": args.input_codec, "avc_overlap_bands": args.overlap_bands,
               "geometry": args.geometry, "clock_model_mhz": {"codec": 1_000_000 / args.period_ps, "ddr": 200},
               "ddr_delay_ns": {"read": 300, "write": 80}, "surface_read_window": args.read_window,
               "encoder_input_bytes": args.pixel_bytes, "fixture_pictures": frame_count,
               "frames": frames if args.overlap else frames[:frame_count], "capture_sha256": digest(capture), "decoders": decoders,
               "oracle_sha256": digest(oracle), "fault_checks": fault_markers,
               "build": command, "replay": replay, "sources": sources, **overlap_metrics}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
