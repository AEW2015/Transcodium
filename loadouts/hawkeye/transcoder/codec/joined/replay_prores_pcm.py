#!/usr/bin/env python3
"""Join the pinned ProRes scaler and a PCM encoder in one persona RTL model."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
TRANSCODER = HERE.parents[1]
REPO = TRANSCODER.parent
DONOR = REPO.parent / "agilex5-hevc-av1"
BUILD = REPO / "build"
FFMPEG = REPO.parent / "pcie_dp_ddr_overlay_a5_es/capture/tools/ffmpeg"
DEC265 = DONOR / "work/1T/mc-camera-final/build/dec265/dec265"
# A full diagnostic picture is 8160×384 PCM bytes. Each coding unit adds
# two syntax bytes. Even allowing an emulation-prevention byte every two
# bytes plus 1024 bytes for headers/trailers fits this aligned aperture.
OUTPUT_CAPACITY = 0x4C0000


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def replace(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"Unexpected staged input near {old!r}")
    return source.replace(old, new)


def replace_region(source, first, after, content):
    start = source.index(first)
    end = source.index(after, start)
    return replace(source, source[start:end], content)


def codec_model_clock(bench, period_ps):
    return replace_region(bench, "    void step() {", "\n};", f"""    void step() {{
        constexpr uint64_t CodecPeriod = {period_ps};
        constexpr uint64_t MemoryPeriod = 5000;
        const uint64_t rise = codec_cycles * CodecPeriod;
        const uint64_t fall = rise + CodecPeriod / 2;
        while (memory_cycles * MemoryPeriod <= rise) memory_edge();
        dut.clk = 1;
        dut.eval();
        while (memory_cycles * MemoryPeriod <= fall) memory_edge();
        dut.clk = 0;
        dut.eval();
        ++codec_cycles;
    }}""")


def avc_nv12_source(scale):
    scale = replace(scale, "module prores_memory_scale (", "module avc_memory_nv12 (")
    scale = replace_region(scale, "    prores_packet_ddr #", "    surface_axi_clock_bridge bridge", """    assign load_ready = 1'b0;
    avc_pcm_nv12_packet #(.PACKET_BASE(PACKET), .SURFACE0(HD0), .SURFACE1(HD1)) packet (
        .clk, .rst(codec_rst), .cmd_valid(accept && valid_lease && valid_preload), .cmd_ready(packet_ready),
        .cmd_bytes, .cmd_slot, .dual_packet, .decode_started,
        .done_valid(packet_done), .done_ready(decode_active), .done_status(packet_status),
        .surface_valid(packet_surface), .published_base(packet_base),
        .awvalid(c.awvalid), .awready(c_response.awready), .awaddr(c.awaddr),
        .wvalid(c.wvalid), .wready(c_response.wready), .wdata(c.wdata), .wstrb(c.wstrb),
        .bvalid(c_response.bvalid), .bready(c.bready), .bresp(c_response.bresp),
        .arvalid(c.arvalid), .arready(c_response.arready), .araddr(c.araddr), .arlen(c.arlen),
        .rvalid(c_response.rvalid), .rready(c.rready), .rlast(c_response.rlast),
        .rresp(c_response.rresp), .rdata(c_response.rdata)
    );
""")
    return scale


def hevc_frontend_sources(write):
    platform = DONOR / "work/platform/pcie-es-uhd-ddr-staged-native/codec"
    receipt = json.loads((BUILD / "hawkeye-integration/hevc-lane-full-synthetic/result.json").read_text())
    files = [platform / (name + ".sv") for name in (
        "codec_ddr_packet_dualclock_owner_with_diag", "codec_ddr_packet_stager", "uhd_ddr_transcode_dualclock",
        "uhd_ddr_transcode", "uhd_surface_axi", "hevc_annexb", "hevc_annexb_ctu", "hevc_cabac_ctu_stream",
        "hevc_ctu_color_map", "hevc_horizontal_reference", "hevc_slice_header_reader",
    )]
    if any(digest(path) != receipt["local_sources"].get(str(path.resolve())) for path in files):
        raise ValueError("The independently verified HEVC source snapshot changed")
    stager = files[1].read_text()
    stager = replace_region(stager, "                CODEC_END:", "                CODEC_ABORT:",
                            """                CODEC_END: if (aborting) state <= CODEC_ABORT;
                           else if (codec_done_valid) begin
                               done_status <= codec_status;
                               state <= COMPLETE;
                           end
""")
    write("codec_ddr_packet_stager.sv", stager)
    memory = (HERE / "hevc_memory_uhd.sv").read_text()
    memory = replace(memory, "REFERENCE0 = 33'h104000000;", "REFERENCE0 = 33'h103001000;")
    memory = replace(memory, "REFERENCE1 = 33'h105000000;", "REFERENCE1 = 33'h104001000;")
    write("hevc_memory_uhd.sv", memory)
    return platform, [path for path in files if path.name not in ("codec_ddr_packet_stager.sv", "uhd_transcode.sv")] + [
        HERE / "hevc_decode_surface_core.sv", HERE / "hevc_uhd_cu_reader.sv"
    ]


def stage(base, out, output_codec, read_window, period_ps, build_sim=True, input_codec="prores",
          encoder_snapshot=None):
    manifest = json.loads((base / "build-inputs.json").read_text())
    originals = base / "sources"
    observed = {path.name: digest(path) for path in originals.iterdir()}
    if observed != manifest["built_sources"]:
        raise ValueError("ProRes source hashes differ from the baseline receipt")
    staged = out / "sources"
    staged.mkdir()
    names = ("prores_memory_av1.sv", "prores_av1_output_stage.sv", "prores_av1_egress_writer.sv")
    artifacts = {}

    def write(name, source):
        path = staged / name
        path.write_text(source)
        artifacts[name] = path
        return path

    # Reuse the original scaler, lease/mailbox, AR isolation and output
    # fencing. Replace the raster AV1 sampling/encoder seam.
    memory = (originals / names[0]).read_text()
    memory = replace(memory, "module prores_memory_av1 (", "module prores_memory_pcm (")
    memory = replace(memory, "22'd3110400", "22'd3133440")
    memory = replace(memory, "    logic [15:0] write_value, first_pair;\n    logic have_first, pair_ready;\n    logic [32:0] pixel_token;",
                     "    logic [7:0] write_value;\n    logic [8:0] pixel_token;\n    logic encoder_start_ready;")
    memory = replace(memory, "encoder_last, encoder_error;", "encoder_last;")
    memory = replace(memory, "leases[source_slot] && source_lease", "source_pitch == 1920 && leases[source_slot] && source_lease")
    memory = replace(memory, "(reader_host_active && reader_offer_ready)", "(reader_host_active && reader_offer_ready && encoder_start_ready)")
    memory = replace(memory, "assign observed_pixel = pixel_token[15:0];", "assign observed_pixel = {8'd0, pixel_token[7:0]};")
    memory = replace(memory, "accepted_pixels <= accepted_pixels + 22'd4;", "accepted_pixels <= accepted_pixels + 22'd1;")
    memory = replace(memory, "if (pixel_token[32])", "if (pixel_token[8])")
    memory = replace(memory, "if (pixel_token[32] !=", "if (pixel_token[8] !=")
    memory = replace(memory, "PIXELS - 22'd4", "PIXELS - 22'd1")
    memory = replace_region(memory, "            if (active && encoder_error", "            if (release_now)", "")
    memory = replace(memory, "accepted_pixels == {reader_bytes[21:2],2'b0}", "accepted_pixels == reader_bytes")
    memory = replace_region(memory, "                // Only groups of four", "                active <= 0;",
                            "                // The failed reader has drained every admitted sample.\n")
    memory = replace(memory, ".host_submit_valid(source_offer)", ".host_submit_valid(source_offer && encoder_start_ready)")
    memory = replace(memory, ".codec_done_data({reader_done_slot,reader_done_lease,reader_done_bytes,reader_done_status})",
                     ".codec_done_data({reader_command[130:98],reader_done_bytes,reader_done_status})")
    memory = replace(memory, "    logic reader_done_slot;\n    logic [31:0] reader_done_lease;\n", "")
    header = out / "header.hex"
    prefix = out / "prefixes.hex"
    header_bytes = len(header.read_text().splitlines()) if output_codec == "hevc" else 1
    memory = replace_region(memory, "    prores_hd_axi_reader reader (", "    // Preserve AR grants", f"""    pcm_coding_unit_reader #(.READ_WINDOW({read_window})) reader (
        .clk(memory_clk), .reset(memory_rst),
        .cmd_valid(reader_submit && reader_memory_active), .cmd_ready(reader_submit_ready),
        .luma_base(reader_command[97:65]), .chroma_base(reader_command[64:32]),
        .sample_valid(write_pixel), .sample_last(write_last), .sample_ready(write_ready), .sample_data(write_value),
        .done_valid(reader_complete), .done_ready(reader_complete_ready),
        .done_bytes(reader_done_bytes), .done_status(reader_done_status),
        .arvalid(h_arvalid), .arready(h_arready), .araddr(h_araddr),
        .rvalid(rvalid && rid == 2), .rready(h_rready), .rlast, .rresp, .rdata
    );
    native_stream_async_fifo #(.WIDTH(9), .DEPTH(128)) pixels (
        .w_clk(memory_clk), .w_reset_n(!memory_rst), .w_valid(write_pixel), .w_ready(write_ready),
        .w_data({{write_last, write_value}}),
        .w_credits(), .w_all_returned(), .r_clk(clk), .r_reset_n(!codec_rst),
        .r_valid(read_pixel), .r_ready(pixel_ready), .r_data(pixel_token), .r_available()
    );
    pcm_picture_encoder #(
        .HEVC(1'b{int(output_codec == "hevc")}), .HEVC_HEADER_BYTES({header_bytes}),
        .HEVC_HEADER("{header}"), .HEVC_PREFIX("{prefix}")
    ) encoder (
        .clk, .reset(codec_rst),
        .start_valid(source_offer && source_ready), .start_ready(encoder_start_ready),
        .sample_valid(active && read_pixel && !fault && !fault_codec), .sample_ready(encoder_ready),
        .sample_data(pixel_token[7:0]), .byte_valid(encoder_valid),
        .byte_ready(byte_ready && byte_valid), .byte_data(encoder_data), .byte_last(encoder_last)
    );

""")
    if input_codec == "avc":
        memory = replace(memory, "    prores_memory_scale source (", "    avc_memory_nv12 source (")
        write("avc_memory_nv12.sv", avc_nv12_source((originals / "prores_memory_scale.sv").read_text()))
    elif input_codec == "hevc":
        memory = replace(memory, "    prores_memory_scale source (", "    hevc_memory_uhd source (")
        memory = replace(memory, "source_pitch == 1920", "source_pitch == 3840")
        memory = replace(memory, "    pcm_coding_unit_reader #", "    hevc_uhd_cu_reader #")
    write("prores_memory_pcm.sv", memory)

    output = (originals / names[1]).read_text()
    output = replace(output, "module prores_av1_output_stage (", "module prores_pcm_output_stage (")
    output = replace(output, "output logic [16:0] done_bytes,", "output logic [22:0] done_bytes,")
    output = replace(output, "logic [16:0] length[2];", "logic [22:0] length[2];")
    output = replace(output, "logic [16:0] writer_bytes;", "logic [22:0] writer_bytes;")
    output = replace(output, "    localparam logic [23:0] OUTPUT0=24'hb40000, OUTPUT1=24'hf40000;\n"
                             "    localparam logic [24:0] LIMIT0=25'h0c00000, LIMIT1=25'h1000000;",
                     "    localparam logic [23:0] OUTPUT0=24'hb40000;\n"
                     "    localparam logic [24:0] LIMIT0=25'h1000000;")
    output = replace(output, "cmd_output_offset[4:0] == 0 && cmd_output_offset >= (cmd_slot ? OUTPUT1 : OUTPUT0) &&\n"
                             "                         {1'b0,cmd_output_offset} + 25'h10000 <= (cmd_slot ? LIMIT1 : LIMIT0);",
                     f"!cmd_slot && cmd_output_offset == OUTPUT0 &&\n"
                     f"                         {{1'b0,cmd_output_offset}} + 25'h{OUTPUT_CAPACITY:x} <= LIMIT0;")
    output = replace(output, "    prores_memory_av1 source (", "    prores_memory_pcm source (")
    output = replace(output, "    prores_av1_egress_writer writer (", "    prores_pcm_egress_writer writer (")
    if input_codec == "hevc":
        output = replace(output, "                capture_busy <= 0;\n",
                         "                capture_busy <= 0;\n"
                         "                if (writer_status != 0 && source_status == 0) output_fault <= 1;\n")
    write("prores_pcm_output_stage.sv", output)

    writer = (originals / names[2]).read_text()
    writer = replace(writer, "module prores_av1_egress_writer (", "module prores_pcm_egress_writer (")
    writer = replace(writer, "logic [16:0] count;", "logic [22:0] count;")
    writer = replace(writer, "output logic [16:0] done_bytes,", "output logic [22:0] done_bytes,")
    writer = replace(writer, " : 17'd0;", " : 23'd0;")
    if writer.count("17'd65536") != 2:
        raise ValueError("Expected both bounded egress count comparisons")
    writer = writer.replace("17'd65536", f"23'h{OUTPUT_CAPACITY:x}")
    write("prores_pcm_egress_writer.sv", writer)

    control = (TRANSCODER / "codec_lane_control.sv").read_text()
    control = replace(control, "module codec_lane_control #(", "module pcm_codec_lane_control #(")
    control = replace(control, "logic [16:0] core_bytes,", "logic [22:0] core_bytes,")
    control = replace(control, "command.output_capacity >= 32'd65536", f"command.output_capacity >= 32'h{OUTPUT_CAPACITY:x}")
    control = replace(control, "{15'd0, core_bytes}", "{9'd0, core_bytes}")
    control = replace(control, "result.keyframe <= phase == 0;", "result.keyframe <= 1;")
    write("pcm_codec_lane_control.sv", control)

    lane = (TRANSCODER / "prores_av1_persona_lane.sv").read_text()
    lane_name = f"{input_codec}_pcm_persona_lane"
    lane = replace(lane, "module prores_av1_persona_lane #(", f"module {lane_name} #(")
    lane = replace(lane, "logic [16:0] core_bytes;", "logic [22:0] core_bytes;")
    lane = replace(lane, "    codec_lane_control #(", "    pcm_codec_lane_control #(")
    lane = replace(lane, "    prores_av1_output_stage core (", "    prores_pcm_output_stage core (")
    if input_codec == "hevc":
        lane = replace(lane, ".MIN_INPUT_BYTES(24'd36)", ".MAX_INPUT_BYTES(24'd65536)")
    write(f"{lane_name}.sv", lane)

    top = (TRANSCODER / "av1/prores_lane_sim.sv").read_text()
    top = replace(top, "    prores_av1_persona_lane #", f"    {lane_name} #")
    top = replace(top, "32'd65536, 64'd0,", f"32'h{OUTPUT_CAPACITY:x}, 64'd0,")
    if input_codec == "hevc":
        top = replace(top, "    hevc_av1_persona_lane #", f"    {lane_name} #")
    write("prores_lane_sim.sv", top)

    bench = (TRANSCODER / "av1/prores_lane_sim.cpp").read_text()
    # The DDR model keeps unaddressable guard bytes beyond the mapped aperture.
    bench = replace(bench, "Test() : ddr(DdrCapacity, Guard)", "Test() : ddr(DdrCapacity + 64, Guard)")
    bench = replace(bench, "65536 + 128, Guard", f"0x{OUTPUT_CAPACITY:x} + 128, Guard")
    bench = replace(bench, "i % 3 == 0, capture", "true, capture")
    bench = replace(bench, "    if (frames.size() == 6) {\n        simulation.run(frames.front(), 8, false, true, capture);\n        simulation.run(frames.front(), 9, true, true, capture);\n    }\n", "")
    if input_codec == "hevc":
        bench = replace(bench, 'frames.size() == 6 || frames.size() == 15, "expected a six- or fifteen-picture HEVC replay"',
                        'frames.size() >= 6 && frames.size() % 3 == 0, "expected complete HEVC I/P/P GOPs"')
    bench = replace(bench, "        const uint64_t arrival = codec_cycles;\n",
                    "        first_hd_request = 0;\n        const uint64_t arrival = codec_cycles;\n")
    bench = replace(bench, "    uint64_t memory_cycles = 0, codec_cycles = 0, read_beats = 0, write_beats = 0;",
                    "    uint64_t memory_cycles = 0, codec_cycles = 0, read_beats = 0, write_beats = 0;\n"
                    "    uint64_t first_hd_request = 0;")
    bench = replace(bench, "        if (dut.arvalid && dut.arready)\n            reads.push_back(",
                    "        if (dut.arvalid && dut.arready && dut.arid == 2 && !first_hd_request)\n"
                    "            first_hd_request = codec_cycles;\n"
                    "        if (dut.arvalid && dut.arready)\n            reads.push_back(")
    bench = replace(bench, '                  << " elapsed_codec_cycles=" << completion - arrival',
                    '                  << " decode_scale_codec_cycles=" << first_hd_request - arrival\n'
                    '                  << " encoder_fence_codec_cycles=" << completion - first_hd_request\n'
                    '                  << " elapsed_codec_cycles=" << completion - arrival')
    if input_codec == "hevc":
        bench = replace(bench, "ReferenceBase * (frame.committed_slot + 1)",
                        "ReferenceBase * (frame.committed_slot + 1) + 4096")
        bench = replace(bench, "constexpr uint64_t DdrCapacity = 0x04000000;",
                        "constexpr uint64_t DdrCapacity = 0x03000000;")
    bench = codec_model_clock(bench, period_ps)
    write("prores_lane_sim.cpp", bench)

    options = manifest["command"]
    top_index = options.index("--top-module")
    sources = [originals / Path(arg).name for arg in options[top_index + 2:]
               if Path(arg).suffix in (".sv", ".v") and Path(arg).name not in names]
    encoders = [TRANSCODER / "hevc/hevc_pcm_encoder.sv", TRANSCODER / "codec/avc_intra_pcm1080.sv"]
    if encoder_snapshot:
        encoders = [encoder_snapshot / path.name for path in encoders]
    for path in encoders:
        write(path.name, path.read_text())
    sources += [TRANSCODER / "hawkeye_frame_pkg.sv", TRANSCODER / "nv12_coding_unit_reader.sv",
                HERE / "pcm_coding_unit_reader.sv", HERE / "pcm_picture_encoder.sv",
                HERE / "nv12_coding_unit_reader_window.sv"]
    if input_codec == "avc":
        decoder = (encoder_snapshot / "avc_intra_pcm_decode1080.sv") if encoder_snapshot else (
            TRANSCODER / "codec/avc_intra_pcm_decode1080.sv")
        write(decoder.name, decoder.read_text())
        sources.append(HERE / "avc_pcm_nv12_packet.sv")
    hevc_options = []
    if input_codec == "hevc":
        platform, sources_for_hevc = hevc_frontend_sources(write)
        sources += sources_for_hevc
        hevc_options = ["-DHAWKEYE_TEST_HEVC", "-CFLAGS", "-DHAWKEYE_TEST_HEVC", f"-I{platform}"]
    sources.extend(artifacts.values())
    command = options[:top_index] + ["--top-module", "prores_lane_sim", f"-I{out}"] + hevc_options + [str(path) for path in sources]
    command[command.index("--Mdir") + 1] = str(out / "obj")
    command[command.index("-j") + 1] = "3"
    tool = Path(command[0])
    environment = os.environ.copy()
    environment.setdefault("VERILATOR_ROOT", str(tool.parents[1] / "share/verilator"))
    environment.setdefault("VERILATOR_BIN", "../../bin/verilator_bin")
    if build_sim:
        with (out / "build.log").open("w") as log:
            subprocess.run(command, env=environment, stdout=log, stderr=subprocess.STDOUT, check=True)
    return command, {str(path): digest(path) for path in sources}


def avc_reencode_input(out):
    archive = BUILD / "hawkeye-codec/prores-to-avc-pcm"
    result = json.loads((archive / "result.json").read_text())
    source = archive / "capture.h264"
    header_file = archive / "avc_intra_pcm_headers.svh"
    if digest(source) != result["elementary_sha256"] or digest(header_file) != result["generated_headers_sha256"]:
        raise ValueError("Admitted AVC input or header template changed")
    headers = avc_headers(header_file)
    stream = out / "input-avc-opposite-id.h264"
    positions = []
    with source.open("rb") as original, stream.open("wb") as encoded:
        for row in (archive / "trace.tsv").read_text().splitlines():
            size = int(row.split()[1])
            access_unit = original.read(size)
            header = access_unit[:len(headers[0])]
            if len(access_unit) != size or header not in headers:
                raise ValueError("Unexpected AVC access unit in the staged fixture")
            positions.append((encoded.tell(), size))
            encoded.write(headers[1 - headers.index(header)])
            encoded.write(access_unit[len(header):])
        if original.read(1):
            raise ValueError("Unaccounted AVC input bytes in the staged fixture")
    return stream, positions


def avc_headers(path):
    headers = [bytes(int(value, 16) for value in re.findall(r"8'h([0-9a-f]{2})", group))
               for group in re.findall(r"\{([^}]+)\}", path.read_text())]
    if len(headers) != 2 or len(headers[0]) != len(headers[1]) or not headers[0]:
        raise ValueError("Expected two supported IDR headers of equal length")
    return headers


def hevc_fixture(out, codec, pictures, archive=None):
    import numpy as np
    from zlib import crc32

    if archive is None:
        archive = DONOR / "work/platform/ddr-gate2b-full-spatial"
    manifest = json.loads((archive / "manifest.json").read_text())
    if pictures > len(manifest["frames"]):
        raise ValueError("The HEVC fixture is shorter than the requested replay")
    source = archive / "input.hevc"
    if digest(source) != manifest["input_hevc_sha256"]:
        raise ValueError("The frozen HEVC input changed")
    raw = out / "input-uhd.i420"
    subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-f", "hevc", "-i", str(source),
                    "-frames:v", str(pictures), "-pix_fmt", "yuv420p", "-f", "rawvideo", str(raw)], check=True)
    reference = runpy.run_path(str(TRANSCODER / "hevc/replay_pcm.py"))
    fixture_headers = BUILD / "hawkeye-integration/prores-to-hevc-rtl-reader"
    for name in ("header.hex", "prefixes.hex"):
        shutil.copyfile(fixture_headers / name, out / name)
    header = bytes.fromhex((out / "header.hex").read_text())
    prefixes = [bytes.fromhex(line) for line in (out / "prefixes.hex").read_text().splitlines()]
    h264_header = out / "avc_intra_pcm_headers.svh"
    shutil.copyfile(BUILD / "hawkeye-codec/prores-to-avc-pcm/avc_intra_pcm_headers.svh", h264_header)
    avc = avc_headers(h264_header)

    oracle = out / ("oracle.hevc" if codec == "hevc" else "oracle.h264")
    cases = out / "cases.txt"
    visible = out / "normalized.i420"
    au_offset = 0
    frame_bytes = 3840 * 2160 * 3 // 2
    with raw.open("rb") as frames, oracle.open("wb") as encoded, cases.open("w") as table, visible.open("wb") as hd:
        for seq, previous in enumerate(manifest["frames"][:pictures]):
            frame = frames.read(frame_bytes)
            if len(frame) != frame_bytes or crc32(frame) != previous["decoded_uhd_crc32"]:
                raise ValueError(f"Stock decoded HEVC picture {seq} differs from the frozen CRC")
            scaled = bytearray()
            offset = 0
            for width, height in ((3840, 2160), (1920, 1080), (1920, 1080)):
                plane = np.frombuffer(frame, dtype=np.uint8, count=width * height, offset=offset)
                plane = plane.reshape((height, width)).astype(np.uint16)
                summed = plane[0::2, 0::2] + plane[0::2, 1::2] + plane[1::2, 0::2] + plane[1::2, 1::2]
                scaled.extend(((summed + 2) >> 2).astype(np.uint8).tobytes())
                offset += width * height
            hd.write(scaled)
            cells = reference["to_ctus"](scaled)
            units = [cells[i:i + 384] for i in range(0, len(cells), 384)]
            if codec == "hevc":
                body = b"".join(prefixes[min(63, i)] + unit for i, unit in enumerate(units))
                coded = header + reference["escape"](body + reference["END"])
            else:
                body = b"\x0d\x00".join(units)
                coded = avc[seq & 1] + reference["escape"](body + b"\x80")
            encoded.write(coded)
            count = previous["bytes"]
            print(f"hevc_{seq}", source, au_offset, count, previous["committed_slot"],
                  previous["decoded_uhd_crc32"], len(coded), file=table)
            au_offset += count
        if frames.read(1):
            raise ValueError("Unaccounted stock decoded input pictures")
    return cases, oracle, digest(visible)


def prepare_fixture(out, output_codec, input_codec):
    if output_codec == "hevc":
        oracle = BUILD / "hawkeye-integration/prores-to-hevc-rtl-reader"
        info = json.loads((oracle / "result.json").read_text())
        elementary = oracle / "capture.hevc"
        elementary_hash = info["encoded_sha256"]
        decoded_hash = info["reconstruction_sha256"]["ffmpeg"]
        lengths = [row["size"] for row in info["metadata"]["packets"]]
        for name in ("header.hex", "prefixes.hex"):
            shutil.copyfile(oracle / name, out / name)
    else:
        oracle = BUILD / "hawkeye-codec/prores-to-avc-pcm"
        info = json.loads((oracle / "result.json").read_text())
        elementary = oracle / "capture.h264"
        elementary_hash = info["elementary_sha256"]
        decoded_hash = info["independent_decoded_sha256"]
        lengths = [int(row.split()[1]) for row in (oracle / "trace.tsv").read_text().splitlines()]
    # Verilator can parse both candidate encoders when elaborating generate.
    shutil.copyfile(BUILD / "hawkeye-codec/prores-to-avc-pcm/avc_intra_pcm_headers.svh",
                    out / "avc_intra_pcm_headers.svh")
    if digest(elementary) != elementary_hash or sum(lengths) != elementary.stat().st_size:
        raise ValueError("The staged encoded oracle changed")
    donor = runpy.run_path(str(DONOR / "work/prores/dual-packet-slot-next/replay.py"))
    fixture, _, pins = donor["INPUTS"]["held-out"]
    if any(digest(path) != pin for path, pin in pins.items()):
        raise ValueError("A compressed or scaled ProRes fixture changed")
    rows = (fixture / "cases.txt").read_text().splitlines()
    avc_input = avc_reencode_input(out) if input_codec == "avc" else None
    cases = out / "cases.txt"
    with cases.open("w") as stream:
        for index, (row, length) in enumerate(zip(rows, lengths, strict=True)):
            fields = row.split()
            if avc_input:
                avc_path, avc_positions = avc_input
                fields[1:4] = [str(avc_path), *map(str, avc_positions[index])]
            print(*fields[:-1], length, file=stream)
    return cases, elementary, decoded_hash


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--input-codec", choices=("prores", "avc", "hevc"), default="prores")
    parser.add_argument("--codec", choices=("hevc", "avc"), default="hevc")
    parser.add_argument("--read-window", type=int, choices=(0, 8, 16, 24), default=0)
    parser.add_argument("--stage-only", action="store_true", help="Write ready-to-register RTL paths without building simulation")
    parser.add_argument("--period-ps", type=int, choices=(8000, 10000), default=10000)
    parser.add_argument("--hevc-pictures", type=int, choices=(6, 15, 24), default=6)
    parser.add_argument("--hevc-fixture-dir", type=Path, help="Verified HEVC elementary stream and manifest directory")
    parser.add_argument("--encoder-snapshot", type=Path, help="Pin the two PCM encoder source files from this directory")
    parser.add_argument("--base", type=Path, default=BUILD / "hawkeye-integration/skip-headers")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True)
    if args.input_codec == "hevc":
        archive = args.hevc_fixture_dir.resolve() if args.hevc_fixture_dir else None
        cases, oracle, decoded_hash = hevc_fixture(out, args.codec, args.hevc_pictures, archive)
        if args.read_window == 0:
            args.read_window = 24
    else:
        cases, oracle, decoded_hash = prepare_fixture(out, args.codec, args.input_codec)
    command, sources = stage(args.base.resolve(), out, args.codec, args.read_window, args.period_ps,
                             build_sim=not args.stage_only, input_codec=args.input_codec,
                             encoder_snapshot=args.encoder_snapshot.resolve() if args.encoder_snapshot else None)
    if args.stage_only:
        rtl_sources = {path: digest for path, digest in sources.items()
                       if Path(path).suffix in (".sv", ".v") and
                       Path(path).name not in ("prores_lane_sim.sv", "prores_concurrent_h2d_test_top.sv")}
        staged_files = {
            "top_module": f"{args.input_codec}_pcm_persona_lane",
            "sources": rtl_sources,
            "include_path": str(out),
            "descriptor_input_max_bytes": 0x10000 if args.input_codec == "hevc" else 0x800000,
            "descriptor_output_capacity_bytes": OUTPUT_CAPACITY,
            "descriptor_output_offset": 0xB40000,
            "raw_reference_offsets": [0x01001000, 0x02001000] if args.input_codec == "hevc" else [],
            "ddr_aperture_bytes": 0x03000000 if args.input_codec == "hevc" else 0x01000000,
            "fixture_table": str(cases),
            "bitstream_oracle": str(oracle),
        }
        (out / "stage-sources.json").write_text(json.dumps(staged_files, indent=2) + "\n")
        print(out / "stage-sources.json")
        return
    capture = out / ("capture.hevc" if args.codec == "hevc" else "capture.h264")
    replay = [str(out / "obj/Vprores_lane_sim"), str(cases), str(oracle), str(capture)]
    with (out / "replay.log").open("w") as log:
        subprocess.run(replay, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1200)
    input_avc = out / "input-avc-opposite-id.h264"
    if args.input_codec == "avc" and args.codec == "avc" and digest(input_avc) == digest(capture):
        raise ValueError("AVC re-encoding failed to change the input IDR IDs")
    if digest(capture) != digest(oracle):
        raise ValueError("Joined encoded output differs from staged oracle")
    ffmpeg = [str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-i", str(capture),
              "-pix_fmt", "yuv420p", "-f", "rawvideo", str(out / "ffmpeg.i420")]
    subprocess.run(ffmpeg, check=True)
    decoders = {"ffmpeg": digest(out / "ffmpeg.i420")}
    decoder_commands = [ffmpeg]
    if args.codec == "hevc":
        dec265 = [str(DEC265), "-q", "-t", "1", "-o", str(out / "libde265.i420"), str(capture)]
        with (out / "libde265.log").open("w") as log:
            subprocess.run(dec265, stdout=log, stderr=subprocess.STDOUT, check=True)
        decoders["libde265"] = digest(out / "libde265.i420")
        decoder_commands.append(dec265)
    if set(decoders.values()) != {decoded_hash}:
        raise ValueError("Decoder reconstruction differs from staged oracle")
    frames = [dict(re.findall(r"(\w+)=(\d+)", line)) for line in (out / "replay.log").read_text().splitlines()
              if "elapsed_codec_cycles=" in line]
    expected_pictures = args.hevc_pictures if args.input_codec == "hevc" else 6
    if len(frames) != expected_pictures or len(cases.read_text().splitlines()) != expected_pictures:
        raise ValueError("The joined replay did not return every expected picture")
    frames = [{key: int(value) for key, value in frame.items()} for frame in frames]
    receipt = {"scope": "Compressed input to fenced all-IDR PCM on one persona RTL over modeled DDR",
               "input_codec": args.input_codec,
               "output_codec": args.codec, "output_capacity": OUTPUT_CAPACITY, "read_window": args.read_window,
               "clock_model_mhz": {"codec": 1_000_000 / args.period_ps, "ddr": 200}, "ddr_delay_ns": {"read": 300, "write": 80},
               "build": command, "sources": sources, "replay": replay, "decoder_commands": decoder_commands,
               "fixture_sha256": digest(cases),
               "input_avc_sha256": digest(input_avc) if input_avc.is_file() else None,
               "oracle_sha256": digest(oracle), "capture_sha256": digest(capture),
               "decoders": decoders, "frames": frames}
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / "result.json", flush=True)


if __name__ == "__main__":
    main()
