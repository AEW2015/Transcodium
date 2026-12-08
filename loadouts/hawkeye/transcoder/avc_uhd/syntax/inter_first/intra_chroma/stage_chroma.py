"""Join coded chroma reconstruction to the sealed live P raster replay."""

from pathlib import Path

from stage_mvd_replay import change

HERE = Path(__file__).resolve().parent
INTER_RECONSTRUCTION = HERE.parent / "reconstruct" / "avc_uhd_inter_transform8_reconstruct.sv"


def stage_reconstruction(path, work):
    source = path.read_text().replace("two prediction-only chroma planes", "two chroma planes", 1)
    source = change(source, "    input logic [511:0] weights,\n",
                    "    input logic [511:0] weights,\n"
                    "    input logic signed [5:0] cb_offset, cr_offset,\n"
                    "    input logic [127:0] cb_weights, cr_weights,\n")
    source = change(source, "CHROMA_OUTPUT, FAILED", "CHROMA_OUTPUT, CHROMA_RESIDUAL_START, CHROMA_RESIDUAL, FAILED")
    source = change(source, "    logic chroma_plane, chroma_failed;\n", """    logic chroma_plane, coded_chroma;
    logic [2559:0] chroma_levels;
    logic [9:0] chroma_received;
    logic [1023:0] chroma_predictors, restored_chroma;
    logic chroma_residual_ready, chroma_residual_valid, chroma_residual_error;
""")
    source = change(source, "    assign out_pixels = phase == CHROMA_OUTPUT ? chroma_pixels : reconstructed;",
                    """    assign out_pixels = phase == CHROMA_OUTPUT ?
        (coded_chroma ? restored_chroma[512*int'(chroma_plane)+:512] : chroma_pixels) : reconstructed;""")
    inter = INTER_RECONSTRUCTION.read_text()
    start = inter.index("    localparam logic [131:0] HIGH_CHROMA_QP")
    end = inter.index("    assign start_ready", start)
    marker = "    always_ff @(posedge clk) begin\n"
    source = change(source, marker, inter[start:end] + """    avc_uhd_intra420_chroma_residual chroma_residual (
        .clk, .reset, .in_valid(phase == CHROMA_RESIDUAL_START), .in_ready(chroma_residual_ready),
        .cb_qp(chroma_qp(saved_qp, cb_offset)), .cr_qp(chroma_qp(saved_qp, cr_offset)),
        .cb_weights, .cr_weights, .prediction_planes(chroma_predictors), .levels(chroma_levels),
        .out_valid(chroma_residual_valid), .out_ready(phase == CHROMA_RESIDUAL),
        .pixels(restored_chroma), .out_error(chroma_residual_error)
    );

""" + marker)
    source = change(source, "                    chroma_failed <= chroma_pattern != 0;",
                    "                    coded_chroma <= chroma_pattern != 0;\n                    chroma_received <= '0;")
    marker = "                        luma_received[coefficient_index[1:0]] <= 1;\n                    end\n"
    source = change(source, marker, """                        luma_received[coefficient_index[1:0]] <= 1;
                    end else if (coefficient_valid && coefficient_index < 14) begin
                        chroma_levels[256 * (int'(coefficient_index) - 4)+:256] <= coefficient_levels[255:0];
                        chroma_received[coefficient_index - 4'd4] <= 1;
                    end
""")
    source = change(source, "(end_error || chroma_failed || luma_received != 4'b1111)",
                    "(end_error || luma_received != 4'b1111 || (coded_chroma && chroma_received != '1))")
    source = change(source, """                    chroma_pixels[64*chroma_row_index+:64] <= chroma_row;
                    if (chroma_last) phase <= chroma_error ? FAILED : CHROMA_OUTPUT;
                end
                CHROMA_OUTPUT: if (out_ready) begin
                    chroma_plane <= 1;
                    phase <= chroma_plane ? IDLE : CHROMA_START;
                end""", """                    if (coded_chroma) chroma_predictors[64 * {chroma_plane, chroma_row_index}+:64] <= chroma_row;
                    else chroma_pixels[64*chroma_row_index+:64] <= chroma_row;
                    if (chroma_last) begin
                        if (chroma_error) phase <= FAILED;
                        else if (!coded_chroma) phase <= CHROMA_OUTPUT;
                        else if (chroma_plane) phase <= CHROMA_RESIDUAL_START;
                        else begin
                            chroma_plane <= 1;
                            phase <= CHROMA_START;
                        end
                    end
                end
                CHROMA_RESIDUAL_START: if (chroma_residual_ready) phase <= CHROMA_RESIDUAL;
                CHROMA_RESIDUAL: if (chroma_residual_valid) begin
                    chroma_plane <= 0;
                    phase <= chroma_residual_error ? FAILED : CHROMA_OUTPUT;
                end
                CHROMA_OUTPUT: if (out_ready) begin
                    chroma_plane <= 1;
                    if (chroma_plane) phase <= IDLE;
                    else if (!coded_chroma) phase <= CHROMA_START;
                end""")
    result = work / path.name
    result.write_text(source)
    return result


def stage_edge_readback(path):
    source = path.read_text()
    source = change(source, "    output logic [7:0]   corner_luma, corner_cb, corner_cr\n",
                    "    output logic [7:0]   corner_luma, corner_cb, corner_cr,\n"
                    "    output logic edge_write_complete,\n"
                    "    output logic [511:0] committed_edges\n")
    source = change(source, "    assign above_luma = top.luma;\n",
                    "    assign committed_edges = {west, line[x]};\n    assign above_luma = top.luma;\n")
    source = change(source, "            commit_pending <= 0;\n",
                    "            {commit_pending, edge_write_complete} <= '0;\n")
    source = change(source, "            if (commit_pending) begin\n",
                    "            edge_write_complete <= commit_pending;\n            if (commit_pending) begin\n")
    path.write_text(source)


def stage_top(path):
    source = path.read_text()
    source = change(source, "    input logic [511:0] intra_weights,\n",
                    "    input logic [511:0] intra_weights,\n"
                    "    input logic [127:0] intra_cb_weights, intra_cr_weights,\n"
                    "    output logic edge_write_complete,\n"
                    "    output logic [511:0] committed_edges,\n")
    source = change(source, "        .pixels(intra_pixels_valid ? intra_pixels : recon_pixels),\n",
                    "        .pixels(intra_pixels_valid ? intra_pixels : recon_pixels),\n"
                    "        .edge_write_complete, .committed_edges,\n")
    source = change(source, "        .qp(intra_qp), .weights(intra_weights),\n",
                    "        .qp(intra_qp), .weights(intra_weights), .cb_offset, .cr_offset,\n"
                    "        .cb_weights(intra_cb_weights), .cr_weights(intra_cr_weights),\n")
    path.write_text(source)


def stage_driver(work):
    path = work / "sony_p_raster_tb.cpp"
    source = path.read_text()
    source = change(source, "check(argc == 5,", "check(argc == 6,")
    marker = '    check(input.eof(), "unexpected trailing native CABAC data");\n'
    source = change(source, marker, marker + """    const IntraCase coded = read_intra(argv[5]);
    dut.load_intra_weights(coded);
    dut.finish_intra(coded, gap);
    dut.check_coded_intra_edges(coded, gap);
""")
    marker = "    std::array<uint8_t, 64> weights{};\n"
    source = change(source, marker, marker + "    std::array<uint8_t, 16> cb_weights{}, cr_weights{};\n")
    marker = "    bytes(test.pixels);\n"
    source = change(source, marker, marker + """    input >> std::ws;
    if (!input.eof()) {
        bytes(test.cb_weights);
        bytes(test.cr_weights);
    } else {
        input.clear();
    }
""")
    path.write_text(source)
    include = work / "p_intra_predict.inc"
    source = include.read_text()
    marker = "        intra_replay = &test;\n"
    source = change(source, marker, marker + """        for (unsigned i = 0; i < test.cb_weights.size(); i += 4) {
            dut.intra_cb_weights[i/4] = 0;
            dut.intra_cr_weights[i/4] = 0;
            for (unsigned b = 0; b < 4; ++b) {
                dut.intra_cb_weights[i/4] |= uint32_t(test.cb_weights[i+b]) << (8*b);
                dut.intra_cr_weights[i/4] |= uint32_t(test.cr_weights[i+b]) << (8*b);
            }
        }
""")
    include.write_text(source + "\n" + (HERE / "check_coded_intra_edges.inc").read_text())
