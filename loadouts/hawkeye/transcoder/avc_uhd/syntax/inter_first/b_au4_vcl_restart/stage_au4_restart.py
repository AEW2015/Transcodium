"""Drive a second original AU4 slice through the same Verilator DUT."""

from stage_au2_prefix import change


def driver(text):
    text = change(text, "class Predictor {\n    VclRaster raster;", """constexpr unsigned second_vcl_start = 3840;
constexpr unsigned second_vcl_end = 7919;

bool native_start(unsigned address) { return address == 0 || address == second_vcl_start; }

class Predictor {
    VclRaster raster;
    unsigned first_in_vcl = 0;""")
    text = change(text, """        if (sample.x == 0) {
            bytes_accepted = 0;""", """        if (native_start(sample.x)) {
            first_in_vcl = sample.x;
            bytes_accepted = 0;""")
    text = change(text, "        check(sample.x < 3840 && (sample.direction == 1 || sample.direction == 4),",
                  "        check(sample.x <= second_vcl_end && (sample.direction == 1 || sample.direction == 4),")
    text = change(text, "dut.slice_top_available == (sample.x / 240 != 0)",
                  "dut.slice_top_available == ((sample.x - first_in_vcl) / 240 != 0)")
    text = change(text, "complete_vcl && sample.x == native_last",
                  "complete_vcl && (sample.x + 1 == second_vcl_start || sample.x == native_last)")
    text = change(text, '    check(count == 3840, "expected the complete original first VCL");',
                  '    check(count == second_vcl_end + 1, "expected both complete original VCLs");')
    text = change(text, "        check(read_case(input, sample) && sample.x == address,",
                  "        if (native_start(address)) sample.tail.clear();\n        check(read_case(input, sample) && sample.x == address,")
    return change(text, "            if (address + 1 < count)\n", "            if (address + 1 != second_vcl_start && address + 1 < count)\n")


def raster(text):
    text = change(text, "// Assemble only the sixteen complete macroblock rows owned by original AU4 VCL1.",
                  "// Assemble the complete macroblock rows owned by the first two original AU4 VCLs.")
    return change(text, "rows_y = 256, rows_c = 128", "rows_y = 528, rows_c = 264")
