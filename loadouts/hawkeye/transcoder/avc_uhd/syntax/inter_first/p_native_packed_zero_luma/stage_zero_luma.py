"""Retire uncoded luma 8x8 prediction without entering the inverse transform."""

from stage_mvd_replay import change


def worker(path):
    source = path.read_text()
    source = change(source, "    input  logic coefficient_valid,\n", "    input  logic coefficient_valid, coefficient_coded,\n")
    source = change(source, "    output logic out_last, out_error\n", "    output logic out_last, out_error, luma8_prediction_copy\n")
    source = change(source, "    logic [1:0] luma_index;\n", "    logic [1:0] luma_index, next_luma_index;\n    logic [3:0] luma8_coded;\n")
    source = change(source, "    assign out_valid = !reset && ((phase == Y_OUTPUT && luma_valid)",
                    "    assign next_luma_index = luma_index + 2'd1;\n"
                    "    assign luma8_prediction_copy = phase == Y_OUTPUT && !luma8_coded[luma_index];\n"
                    "    assign out_valid = !reset && ((phase == Y_OUTPUT && (luma_valid || luma8_prediction_copy))")
    source = change(source, "phase == Y4_OUTPUT ? luma4_pixels : luma_pixels;", "phase == Y4_OUTPUT ? luma4_pixels :\n"
                    "                        luma8_prediction_copy ? luma_prediction : luma_pixels;")
    source = change(source, ".prediction(luma_prediction), .out_valid(luma_valid), .out_ready(phase == Y_OUTPUT && out_ready),",
                    ".prediction(luma_prediction), .out_valid(luma_valid),\n"
                    "        .out_ready(phase == Y_OUTPUT && !luma8_prediction_copy && out_ready),")
    source = change(source, "                coded_luma4 <= 0;\n", "                coded_luma4 <= 0;\n                luma8_coded <= '0;\n")
    source = change(source, "                    have_qp <= 1;\n",
                    "                    have_qp <= 1;\n                    if (qp > 51) collect_failed <= 1;\n")
    source = change(source, """                    else
                        luma_levels[coefficient_index[1:0]] <= coefficient_levels;
""", """                    else begin
                        luma_levels[coefficient_index[1:0]] <= coefficient_levels;
                        luma8_coded[coefficient_index[1:0]] <= coefficient_coded;
                    end
""")
    source = change(source, "phase <= collect_failed ? FAILED : coded_luma4 ? Y4_START : Y_SCALE;",
                    "phase <= collect_failed ? FAILED : coded_luma4 ? Y4_START : luma8_coded[0] ? Y_SCALE : Y_OUTPUT;")
    source = change(source, "                luma_index <= luma_index + 1'b1;\n", "                luma_index <= next_luma_index;\n")
    source = change(source, "                phase <= luma_index == 3 ? CHROMA_START : Y_SCALE;",
                    "                phase <= luma_index == 3 ? CHROMA_START : luma8_coded[next_luma_index] ? Y_SCALE : Y_OUTPUT;")
    path.write_text(source)


def top(path):
    source = path.read_text()
    source = change(source, "    output logic         recon_last, recon_error,\n",
                    "    output logic         recon_last, recon_error, luma8_prediction_copy,\n")
    source = change(source, ".coefficient_valid(block_valid && block_ready), .coefficient_ready(recon_coefficient_ready),",
                    ".coefficient_valid(block_valid && block_ready), .coefficient_coded(block_coded),\n"
                    "        .coefficient_ready(recon_coefficient_ready),")
    source = change(source, ".out_last(recon_last), .out_error(recon_error)\n",
                    ".out_last(recon_last), .out_error(recon_error), .luma8_prediction_copy\n")
    path.write_text(source)


def driver(path):
    source = path.read_text()
    source = change(source, "    unsigned maximum_reference_beats = 0;\n",
                    "    unsigned maximum_reference_beats = 0, luma8_copies = 0;\n")
    source = change(source, "    unsigned peak_beats() const { return maximum_reference_beats; }\n",
                    "    unsigned peak_beats() const { return maximum_reference_beats; }\n"
                    "    unsigned copied_luma8() const { return luma8_copies; }\n")
    source = change(source, "                if (dut.recon_ready) ++reconstructed;\n", """                const bool expected_copy = sample.blocks.size() == 14 && reconstructed < 4 &&
                                           !sample.blocks[reconstructed].coded;
                check(dut.luma8_prediction_copy == expected_copy, "uncoded luma output did not use predictor-copy handshake");
                if (dut.recon_ready) {
                    luma8_copies += dut.luma8_prediction_copy;
                    ++reconstructed;
                }
""")
    source = change(source, "    NativeCase sample;\n", "    NativeCase sample;\n    uint64_t prior_cycles = 0;\n    unsigned prior_copies = 0;\n")
    source = change(source, "            if (sample.source_terminate) dut.report_native_terminate();\n", """            if (sample.source_terminate) {
                dut.report_native_terminate();
                std::cerr << "VCL_ELAPSED " << sample.x << ' ' << dut.cycles() - prior_cycles << ' '
                          << dut.copied_luma8() - prior_copies << '\\n';
                prior_cycles = dut.cycles();
                prior_copies = dut.copied_luma8();
            }
""")
    path.write_text(source)
