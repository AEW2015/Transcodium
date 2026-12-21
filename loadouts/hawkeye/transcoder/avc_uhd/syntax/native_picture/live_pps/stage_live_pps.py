"""Stage the first-VCL ingress scoreboard and prefix parser with live PPS metadata."""

from stage_au0_ingress import driver as ingress_driver


TOP = "sony_au0_live_pps_tb"


def change(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"expected one pinned PPS integration anchor for {before!r}")
    return text.replace(before, after)


def prefix(text):
    text = change(text, "    output logic        event_prefix_last,", """    output logic        event_prefix_last,
    output logic signed [6:0] event_pps_chroma_offset,
    output logic [7:0] event_pps_scaling_start,""")
    text = change(text, "        event_scaling_matrix <= 0;", """        event_scaling_matrix <= 0;
        event_pps_chroma_offset <= 0;
        event_pps_scaling_start <= 0;""")
    text = change(text, "                        PPS_DEBLOCK: deblock_present <= field_value[0];",
                  """                        PPS_CHROMA_QP: begin
                            if (signed_field_value < -12 || signed_field_value > 12) report(BAD_SYNTAX);
                            else event_pps_chroma_offset <= signed_field_value[6:0];
                        end
                        PPS_DEBLOCK: deblock_present <= field_value[0];""")
    text = change(text, "                            event_scaling_matrix <= field_value[0];",
                  """                            event_scaling_matrix <= field_value[0];
                            event_pps_scaling_start <= next_bit_index;""")
    return change(text, "else if (is_slice && event_error == 0) phase <= FORWARD;",
                  "else if ((is_slice || event_nal_type == 8) && event_error == 0) phase <= FORWARD;")


def framer_wrapper(text):
    return change(text, "    output logic event_prefix_last,", """    output logic event_prefix_last,
    output logic signed [6:0] event_pps_chroma_offset,
    output logic [7:0] event_pps_scaling_start,""")


def top(text):
    text = change(text, "module sony_au0_ingress_tb (", f"module {TOP} (")
    text = change(text, """    input logic signed [6:0] cb_offset, cr_offset,
    input logic [127:0] i16_weights, cb_weights, cr_weights,
    input logic [511:0] i8_weights,""", """    output logic pps_loaded, pps_load_error, pps_weight_valid,
    output logic [7:0] observed_pps, pps_weight_value, pps_scaling_start,
    output logic [10:0] pps_scaling_end,
    output logic [2:0] pps_weight_list,
    output logic [5:0] pps_weight_index,
    output logic signed [6:0] pps_cb_offset, pps_cr_offset,""")
    text = change(text, """    logic event_transform8x8;""", """    logic event_transform8x8, event_scaling_matrix;
    logic signed [6:0] event_pps_chroma_offset;
    logic [7:0] event_pps_scaling_start;
    logic pps_supported, pps_ready, pps_data_ready, pps_lookup_valid, pps_forwarding;
    logic [7:0] active_pps, lookup_pps;
    logic signed [6:0] cb_offset, cr_offset;
    logic [127:0] i16_weights, cb_weights, cr_weights;
    logic [511:0] i8_weights;""")
    text = change(text, "    logic [1:0] transform8x8;\n", "")
    text = change(text, "    assign slice_supported = header_pps_id[7:1] == 7'd1 && transform8x8[header_pps_id[0]];",
                  """    assign pps_supported = event_nal_type == 8 && event_error == 0 &&
                           event_transform8x8 && event_scaling_matrix;
    assign lookup_pps = event_valid && slice_is_idr ? header_pps_id : active_pps;
    assign slice_supported = pps_lookup_valid;""")
    text = change(text, "    assign event_ready = !core_valid || core_ready;",
                  "    assign event_ready = pps_ready && (!core_valid || core_ready);")
    text = change(text, "    assign header_accepted = core_valid && core_ready;",
                  "    assign header_accepted = core_valid && event_ready;")
    text = change(text, """    assign slice_data_ready = !forwarding || decoder_data_ready;""",
                  """    assign slice_data_ready = pps_forwarding ? pps_data_ready : !forwarding || decoder_data_ready;

    avc_sony_live_pps pps (
        .clk, .reset(rst), .start_valid(event_valid && pps_supported), .start_ready(pps_ready),
        .pps_id(header_pps_id), .prefix(event_prefix), .prefix_count(event_prefix_bytes), .prefix_last(event_prefix_last),
        .scaling_start(event_pps_scaling_start), .first_chroma_offset(event_pps_chroma_offset),
        .data_valid(slice_data_valid && pps_forwarding), .data_ready(pps_data_ready), .data_last(slice_data_last),
        .data_error(slice_data_error), .data_count(slice_data_count), .data(slice_data),
        .lookup_id(lookup_pps), .lookup_valid(pps_lookup_valid), .cb_offset, .cr_offset,
        .i16_weights, .cb_weights, .cr_weights, .i8_weights,
        .weight_valid(pps_weight_valid), .observed_pps, .weight_list(pps_weight_list),
        .weight_index(pps_weight_index), .weight_value(pps_weight_value),
        .done_valid(pps_loaded), .done_error(pps_load_error),
        .observed_cb_offset(pps_cb_offset), .observed_cr_offset(pps_cr_offset),
        .observed_scaling_start(pps_scaling_start), .observed_scaling_end(pps_scaling_end)
    );""")
    text = change(text, "            transform8x8 <= '0;", """            active_pps <= '0;
            pps_forwarding <= 0;""")
    text = change(text, """        end else if (event_valid && event_ready) begin
            forwarding <= header_accepted;""", """        end else if (pps_loaded) begin
            pps_forwarding <= 0;
            if (pps_load_error) ingress_error <= 3'd6;
        end else if (event_valid && event_ready) begin
            forwarding <= header_accepted;
            pps_forwarding <= pps_supported;""")
    text = change(text, """            else if (event_nal_type == 8 && header_pps_id[7:1] == 7'd1)
                transform8x8[header_pps_id[0]] <= event_transform8x8;
            else if ((slice_is_idr && !slice_supported) || event_nal_type == 1)""",
                  """            else if ((slice_is_idr && !slice_supported) || event_nal_type == 1 ||
                     (event_nal_type == 8 && !pps_supported))""")
    text = change(text, """            if (header_accepted)
                active_first_mb <= header_first_mb;""", """            if (header_accepted) begin
                active_first_mb <= header_first_mb;
                active_pps <= header_pps_id;
            end""")
    text = change(text, ".event_valid, .event_ready, .event_error, .event_nal_type, .event_transform8x8,",
                  """.event_valid, .event_ready, .event_error, .event_nal_type, .event_transform8x8, .event_scaling_matrix,
        .event_pps_chroma_offset, .event_pps_scaling_start,""")
    return change(text, ".event_valid(core_valid), .event_ready(core_ready)",
                  ".event_valid(core_valid && pps_ready), .event_ready(core_ready)")


def driver(text):
    text = ingress_driver(text).replace("Vsony_au0_ingress_tb", f"V{TOP}")
    begin = text.index("    void start(const Source& source) {")
    end = text.index("\npublic:", begin)
    text = text[:begin] + """    void observe_pps() const {
        if (dut.pps_weight_valid)
            std::cout << "WEIGHT " << unsigned(dut.observed_pps) << ' ' << unsigned(dut.pps_weight_list)
                      << ' ' << unsigned(dut.pps_weight_index) << ' ' << unsigned(dut.pps_weight_value) << '\\n';
        if (dut.pps_loaded)
            std::cout << "PPS " << unsigned(dut.observed_pps) << ' ' << unsigned(dut.pps_load_error)
                      << ' ' << int((dut.pps_cb_offset ^ 64) - 64) << ' ' << int((dut.pps_cr_offset ^ 64) - 64)
                      << ' ' << unsigned(dut.pps_scaling_start) << ' ' << unsigned(dut.pps_scaling_end) << '\\n';
    }
""" + text[end:]
    text = change(text, "        start(source);\n        unsigned sent = 0, cycle = 0, last_pixels = 0;",
                  "        unsigned sent = 0, cycle = 0, last_pixels = 0;")
    text = change(text, """            if (dut.ingress_error != 0)""", """            observe_pps();
            if (dut.ingress_error != 0)""")
    text = change(text, """    void reject(const Source& source, const std::vector<uint8_t>& annexb, const std::string& scenario) {
        const bool missing_pps = scenario == "missing-pps";
        require(missing_pps || scenario == "truncated-payload", "unknown native ingress scenario");
        start(source);""", """    void reject(const std::vector<uint8_t>& annexb, const std::string& scenario) {
        const bool missing_pps = scenario == "missing-pps";
        const bool pps_fault = scenario == "truncated-pps";
        require(missing_pps || pps_fault || scenario == "truncated-payload", "unknown native ingress scenario");""")
    text = change(text, """            if (dut.ingress_error) {
                require(missing_pps && dut.ingress_error == 4 && header_count == 0 && pixels_retired == 0,
                        "unexpected negative ingress admission");
                std::cout << "REJECT " << unsigned(dut.ingress_error) << " 0 0\\n";""",
                  """            observe_pps();
            if (dut.ingress_error) {
                require(((missing_pps && dut.ingress_error == 4) || (pps_fault && dut.ingress_error == 6)) &&
                        header_count == 0 && pixels_retired == 0, "unexpected negative ingress admission");
                std::cout << "REJECT " << unsigned(dut.ingress_error) << " 0 0\\n";""")
    text = change(text, "require(!missing_pps && dut.done_error", "require(!missing_pps && !pps_fault && dut.done_error")
    return change(text, "replay.reject(source, annexb, scenario);", "replay.reject(annexb, scenario);")
