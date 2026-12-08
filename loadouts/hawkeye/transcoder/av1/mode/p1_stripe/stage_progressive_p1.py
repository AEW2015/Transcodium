"""Thread provisional, individually fenced NV12 stripes into the P1 model."""

from pathlib import Path

from stage_p1_stripe import EXTRA, SOURCE, replace


FENCES = f"{EXTRA}/prores_nv12_stripe_fences.sv"


def progressive_sources(model):
    variants = {FENCES: Path(__file__).with_name(Path(FENCES).name).read_bytes()}

    def patch(name, *edits):
        text = (model / name).read_text()
        for old, new in edits:
            text = replace(text, old, new)
        variants[name] = text.encode()

    patch("codec-rtl/prores_half_nv12_bank2b.sv",
          ("    output logic [ADDR_BITS-1:0] published_base,", "    output logic [ADDR_BITS-1:0] published_base,\n"
           "    output logic [16:0] stripes_fenced,"),
          ("    assign bad_response = response && (bresp != 0 || bid != 0);",
           """    assign bad_response = response && (bresp != 0 || bid != 0);
    prores_nv12_stripe_fences fences (
        .clk,.rst,.launch,.issue,.issue_line(completed_line[selected]),.response,
        .response_error(bad_response),.abort_frame,.ready(stripes_fenced),.fault()
    );"""))
    patch("codec-rtl/prores_packet_ddr.sv",
          ("    output logic [32:0] published_base,", "    output logic [32:0] published_base,\n"
           "    output logic [16:0] stripes_fenced,"),
          (".published_base(writer_base),.awvalid(writer_awvalid)",
           ".published_base(writer_base),.stripes_fenced,.awvalid(writer_awvalid)"))
    patch("codec-rtl/prores_memory_scale.sv",
          ("    output logic [31:0] done_pitch,", "    output logic [31:0] done_pitch,\n"
           "    output logic [16:0] stripes0, stripes1,"),
          ("    logic [32:0] packet_base;", "    logic [32:0] packet_base;\n"
           "    logic [16:0] packet_stripes;\n    logic stripes_live;"),
          ("    assign done_pitch = 32'd1920;",
           """    assign done_pitch = 32'd1920;
    assign stripes0 = leased[0] ? '1 : decode_active && !decode_slot && stripes_live ? packet_stripes : '0;
    assign stripes1 = leased[1] ? '1 : decode_active &&  decode_slot && stripes_live ? packet_stripes : '0;

    always_ff @(posedge clk) begin
        if (codec_rst || accept || packet_done) stripes_live <= 1'b0;
        else if (decode_started) stripes_live <= 1'b1;
    end"""),
          (".published_base(packet_base),", ".published_base(packet_base),.stripes_fenced(packet_stripes),"))
    patch(f"{EXTRA}/av1_camera_stripe_packet.sv",
          ("    input logic frame_start_valid,", "    input logic frame_start_valid,\n"
           "    input logic [16:0] stripes_fenced,"),
          ("next_fill <= 16 && !frame_error && !abort_frame;",
           "next_fill <= 16 && stripes_fenced[next_fill] && !frame_error && !abort_frame;"))
    patch(SOURCE,
          ("    logic [32:0] source_y, source_uv;", "    logic [32:0] source_y, source_uv;\n"
           "    logic [16:0] stripes0, stripes1, source_stripes, active_stripes;\n"
           "    logic source_confirmed, confirm_source, source_failed;"),
          ("source_lease != 0 && leases[source_slot] &&",
           "source_lease != 0 && (leases[source_slot] || source_stripes[0]) &&"),
          ("    assign active_lease_matches = leases[done_slot] && done_lease == (done_slot ? lease1 : lease0);\n"
           "    assign packet_offer = !codec_rst && state == IDLE && !recovery_required &&\n"
           "                          source_done && source_status == 0 && source_lease_matches;\n"
           "    assign source_ready = !codec_rst && state == IDLE && !fault &&\n"
           "                          (source_status != 0 || !source_lease_matches || recovery_required || packet_ready);",
           """    assign source_stripes = source_slot ? stripes1 : stripes0;
    assign active_stripes = done_slot ? stripes1 : stripes0;
    assign active_lease_matches = done_lease == (done_slot ? lease1 : lease0) &&
                                  (!source_confirmed || leases[done_slot]);
    assign packet_offer = !codec_rst && state == IDLE && !recovery_required && source_lease_matches &&
                          (source_done ? source_status == 0 : source_stripes[0]);
    assign confirm_source = state == ACTIVE && !source_confirmed && source_done &&
                            source_slot == done_slot && source_lease == done_lease;
    assign source_failed = confirm_source && source_status != 0;
    assign source_ready = !codec_rst && !fault && (confirm_source ||
                          (state == IDLE && (source_status != 0 || !source_lease_matches ||
                                             recovery_required || packet_ready)));"""),
          ("active_fault = packet_error || source_recovery || fault_codec || !active_lease_matches ||",
           "active_fault = packet_error || source_recovery || fault_codec || source_failed || !active_lease_matches ||"),
          ("state == ACTIVE && packet_done && !active_fault;", "state == ACTIVE && packet_done && source_confirmed && !active_fault;"),
          ("state == ACTIVE && !active_fault && packet_valid;", "state == ACTIVE && source_confirmed && !active_fault && packet_valid;"),
          ("            output_closed <= 1'b0;\n        end else", "            output_closed <= 1'b0;\n"
           "            source_confirmed <= 1'b0;\n        end else"),
          ("            IDLE: if (source_done && source_ready) begin",
           "            IDLE: if ((source_done && source_ready) || (packet_offer && packet_ready)) begin"),
          ("                if (source_status != 0 || !source_lease_matches || recovery_required) begin\n"
           "                    done_status <= source_status != 0 ? source_status :",
           "                source_confirmed <= source_done && source_status == 0;\n"
           "                if ((source_done && source_status != 0) || !source_lease_matches || recovery_required) begin\n"
           "                    done_status <= source_done && source_status != 0 ? source_status :"),
          ("            ACTIVE: begin\n                if (byte_valid", "            ACTIVE: begin\n"
           "                if (confirm_source && source_status == 0) source_confirmed <= 1'b1;\n"
           "                if (byte_valid"),
          ("done_status <= !active_lease_matches || (packet_done && !packet_done_matches) ?",
           "done_status <= source_failed ? source_status :\n"
           "                                   !active_lease_matches || (packet_done && !packet_done_matches) ?"),
          (".done_pitch(source_pitch),", ".done_pitch(source_pitch),.stripes0,.stripes1,"),
          (".abort_frame(fault || source_recovery || fault_codec),", ".abort_frame(fault || source_recovery || fault_codec || source_failed),"),
          (".frame_start_ready(packet_ready),", ".frame_start_ready(packet_ready),.stripes_fenced(active_stripes),"),
          (".out_ready(state == ACTIVE && !active_fault && byte_ready),",
           ".out_ready(state == ACTIVE && source_confirmed && !active_fault && byte_ready),"))
    return variants
