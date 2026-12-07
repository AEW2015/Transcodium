"""Connect the pinned ProRes lane's HD pixel FIFO and egress to a shared encoder."""

import json
from pathlib import Path
import re
import sys

CODEC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODEC))
from replay_av1_context import bank_context_with_publication
from replay_prores import digest, replace


def four_pixel_reader(base):
    source = replace(base, "output logic [15:0] pixel,", "output logic [31:0] pixel,")
    source = replace(source, "logic [4:0] second_sample;", "logic [4:0] sample_step;")
    source = replace(source, """    assign second_sample = address[4:0] + (plane == 0 ? 5'd1 : 5'd2);
    assign pixel[7:0] = line_data[line_head][{address[4:0],3'd0}+:8];
    assign pixel[15:8] = line_data[line_head][{second_sample,3'd0}+:8];""", """    assign sample_step = plane == 0 ? 5'd1 : 5'd2;
    for (genvar sample = 0; sample < 4; sample++) begin : group_samples
        wire [4:0] offset = address[4:0] + 5'(sample) * sample_step;
        assign pixel[sample * 8 +: 8] = line_data[line_head][{offset,3'd0}+:8];
    end""")
    source = replace(source, "column == (plane == 0 ? 1918 : 958)", "column == (plane == 0 ? 1916 : 956)")
    source = replace(source, "address[4:0] == 5'd30 : address[4:0] >= 5'd28",
                     "address[4:0] == 5'd28 : address[4:0] >= 5'd24")
    source = replace(source, "done_bytes <= done_bytes + 22'd2;", "done_bytes <= done_bytes + 22'd4;")
    source = replace(source, "column <= column + 11'd2;", "column <= column + 11'd4;")
    return replace(source, "address <= address + (plane == 0 ? 33'd2 : 33'd4);",
                   "address <= address + (plane == 0 ? 33'd4 : 33'd8);")


def memory_lane(base, wide_reader=False):
    source = replace(base, "module prores_memory_av1 (", "module prores_memory_av1_shared (")
    source = replace(source, "    output logic quiesced, recovery_required,", """    output logic quiesced, recovery_required,
    av1_encoder_link.lane encoder_link,
    output logic context_owned,""")
    source = replace(source, "    assign pixel_ready = active && (fault || fault_codec || encoder_ready);",
                     "    assign pixel_ready = active && (fault || fault_codec || (context_owned && encoder_ready));")
    source = replace(source, "        if (codec_rst) begin\n            active <= 0;",
                     "        if (codec_rst) begin\n            context_owned <= 0;\n            active <= 0;")
    source = replace(source, "            if (report && done_ready) report <= 0;", """            if (encoder_link.grant) context_owned <= 1;
            if (encoder_link.abort_frame || (report && done_ready)) context_owned <= 0;
            if (report && done_ready) report <= 0;""")
    if wide_reader:
        source = replace(source, "    logic [15:0] write_value, first_pair;\n    logic have_first, pair_ready;",
                         "    logic [31:0] write_value;")
        assembly_start = source.index("    // A stalled FIFO may leave the first pair")
        fifo_start = source.index("    native_stream_async_fifo #(.WIDTH(33),.DEPTH(128))", assembly_start)
        source = source[:assembly_start] + source[fifo_start:]
        source = replace(source, ".w_valid(write_pixel && have_first),.w_ready(pair_ready),\n"
                         "        .w_data({write_last,write_value,first_pair}),",
                         ".w_valid(write_pixel),.w_ready(write_ready),\n        .w_data({write_last,write_value}),")
    first = source.index("    av1_dc_gop1080 #(.INPUT_BYTES(4)) encoder (")
    last = source.index("    // Preserve AR grants while stalled.", first)
    return source[:first] + """    assign encoder_link.request = !codec_rst && active && !context_owned && !fault && !fault_codec;
    assign encoder_link.pixel_valid = !codec_rst && active && context_owned && read_pixel && !fault && !fault_codec;
    assign encoder_link.pixels = pixel_token[31:0];
    assign encoder_link.byte_ready = byte_ready && byte_valid;
    assign encoder_link.abort_frame = context_owned && (codec_rst || fault || fault_codec || encoder_error);
    assign encoder_link.publish = 0;
    assign encoder_link.publish_ok = 0;
    assign encoder_link.reset_context = 0;
    assign encoder_ready = encoder_link.pixel_ready;
    assign encoder_valid = encoder_link.byte_valid;
    assign encoder_last = encoder_link.byte_last;
    assign encoder_data = encoder_link.byte_data;
    assign encoder_error = encoder_link.error;

""" + source[last:]


def output_stage(base):
    source = replace(base, "module prores_av1_output_stage (", "module prores_av1_output_stage_shared (")
    source = replace(source, "    output logic quiesced, memory_idle, recovery_required,", """    output logic quiesced, memory_idle, recovery_required,
    av1_encoder_link.lane encoder_link,
    input logic reset_context,""")
    source = replace(source, "    logic source_slot,m_byte_valid,m_byte_last,m_byte_ready;", """    logic source_slot,m_byte_valid,m_byte_last,m_byte_ready;
    logic source_context_owned, completion_candidate, can_publish;
    av1_encoder_link source_link();""")
    source = replace(source, "    assign complete = capture_busy && source_done && writer_done;", """    assign completion_candidate = capture_busy && source_done && writer_done;
    assign can_publish = active_tuple && capture_slot == source_slot && writer_status == 0 &&
                         !revoked[capture_slot] && !cancel_matches(capture_slot) && !b_fault && !output_fault && ready_codec;
    assign complete = completion_candidate && (!source_context_owned || encoder_link.publish_ready);
    assign encoder_link.request = source_link.request;
    assign encoder_link.pixel_valid = source_link.pixel_valid;
    assign encoder_link.pixels = source_link.pixels;
    assign encoder_link.byte_ready = source_link.byte_ready;
    assign encoder_link.abort_frame = source_link.abort_frame;
    assign encoder_link.publish = completion_candidate && source_context_owned;
    assign encoder_link.publish_ok = can_publish;
    assign encoder_link.reset_context = reset_context;
    assign source_link.grant = encoder_link.grant;
    assign source_link.pixel_ready = encoder_link.pixel_ready;
    assign source_link.byte_valid = encoder_link.byte_valid;
    assign source_link.byte_last = encoder_link.byte_last;
    assign source_link.byte_data = encoder_link.byte_data;
    assign source_link.publish_ready = encoder_link.publish_ready;
    assign source_link.error = encoder_link.error;""")
    return replace(source, "    prores_memory_av1 source (\n        .clk,.memory_clk,.rst,.memory_ready,.quiesce,.allow_overlap,.dual_packet,",
                   """    prores_memory_av1_shared source (
        .clk,.memory_clk,.rst,.memory_ready,.quiesce,.allow_overlap,.dual_packet,
        .encoder_link(source_link),.context_owned(source_context_owned),""")


def persona_lane(base):
    source = replace(base, "module prores_av1_persona_lane #(", "module prores_av1_shared_lane #(")
    source = replace(source, "    output logic recovery_required,", """    output logic recovery_required,
    av1_encoder_link.lane encoder_link,
    output logic read_started, read_slot,""")
    source = replace(source, "    prores_av1_output_stage core (", """    prores_av1_output_stage_shared core (
        .encoder_link,.reset_context(core_reset && !reset),""")
    return replace(source, ".scale_started(), .scale_slot(), .read_started(), .read_slot(),",
                   ".scale_started(), .scale_slot(), .read_started, .read_slot,")


def stage(base, out, repo, wide_reader=False):
    out.mkdir(parents=True)
    pinned = json.loads((base / "build-inputs.json").read_text())
    source = base / "sources"
    if {file.name: digest(file) for file in source.iterdir()} != pinned["built_sources"]:
        raise ValueError("AV1-wide ProRes sources do not match the saved build")
    transforms = {"prores_memory_av1.sv": ("prores_memory_av1_shared.sv", lambda text: memory_lane(text, wide_reader)),
                  "prores_av1_output_stage.sv": ("prores_av1_output_stage_shared.sv", output_stage),
                  "av1_dc_gop1080.sv": ("av1_dc_gop1080_two_stream.sv", bank_context_with_publication)}
    if wide_reader:
        transforms["prores_hd_axi_reader.sv"] = ("prores_hd_axi_reader.sv", four_pixel_reader)
    staged = []
    for arg in pinned["command"]:
        path = Path(arg)
        if path.parent != source or path.suffix not in (".sv", ".v"):
            continue
        if path.name in transforms:
            name, transform = transforms[path.name]
            destination = out / name
            destination.write_text(transform(path.read_text()))
            staged.append(destination)
        elif path.name != "prores_concurrent_h2d_test_top.sv":
            staged.append(path)
    lane = out / "prores_av1_shared_lane.sv"
    lane.write_text(persona_lane((repo / "transcoder/prores_av1_persona_lane.sv").read_text()))
    return pinned, [*staged, lane]


def stage_four_workers(primary, alternate, out, two_slot_lane, wide_reader=False):
    variant = alternate / "sources"
    manifest = json.loads((alternate / "build-inputs.json").read_text())["built_sources"]
    if {file.name: digest(file) for file in variant.iterdir()} != manifest:
        raise ValueError("Four-worker alternate does not match its sealed build manifest")
    decoder_chain = ("prores_uhd_parser", "prores_frame_decode_worker", "prores_frame_decode",
                     "prores_frame_half_nv12", "prores_packet_ddr", "prores_memory_scale")
    allowed = {name + ".sv" for name in decoder_chain}
    if set(primary) != set(manifest) or any(manifest[name] != primary[name] for name in manifest if name not in allowed):
        raise ValueError("Four-worker alternate changes sources outside the cloned ProRes decoder chain")
    sources = {name: (variant / f"{name}.sv").read_text() for name in decoder_chain}
    sources["prores_memory_av1_shared"] = memory_lane((variant / "prores_memory_av1.sv").read_text(), wide_reader)
    sources["prores_av1_output_stage_shared"] = output_stage((variant / "prores_av1_output_stage.sv").read_text())
    sources["prores_two_slot_lane"] = two_slot_lane.read_text()
    renamed = {name: f"{name}_four" for name in sources}
    pattern = re.compile(r"\b(?:" + "|".join(renamed) + r")\b")
    output = []
    for name, source in sources.items():
        path = out / f"{renamed[name]}.sv"
        path.write_text(pattern.sub(lambda match: renamed[match.group()], source))
        output.append(path)
    selector = out / "prores_asymmetric_lane.sv"
    interface = sources["prores_two_slot_lane"].split("\n);\n", 1)[0]
    interface = replace(interface, "module prores_two_slot_lane #(", "module prores_asymmetric_lane #(")
    interface = replace(interface, "parameter logic [63:0] DDR_BASE = 0", "parameter logic [63:0] DDR_BASE = 0,\n    parameter bit FOUR_WORKERS = 0")
    selector.write_text(interface + """
);
    if (FOUR_WORKERS) begin : width_four
        prores_two_slot_lane_four #(.DDR_BASE(DDR_BASE)) lane (.*);
    end else begin : width_two
        prores_two_slot_lane #(.DDR_BASE(DDR_BASE)) lane (.*);
    end
endmodule
""")
    return [*output, selector]
