"""Checked three-stage inverse DCT on the q116 transpose-memory core."""

from pathlib import Path

from replay_wide_av1_transport import replace
from stage_p1_wide_av1 import sha


RTL = "codec-rtl/p1-stripe"
LINE = f"{RTL}/av1_dct_line.sv"
SQUARE = f"{RTL}/av1_dct_square_core.sv"
PROFILE = "interleaved-four-vector-inverse-dct"
CONTROL_SHA = {
    LINE: "4d53c86453b9a48afcf5bb880ea17045e0983343b64e30f84c3dc876d9bf7634",
    SQUARE: "42cb7c8178f47b6774e3953a7bcc919733e4978065d893aa0ff90a87adbd28e4",
}


def sources(project):
    control = {name: (project / name).read_bytes() for name in CONTROL_SHA}
    if {name: sha(data) for name, data in control.items()} != CONTROL_SHA:
        raise ValueError("the exact q116 DCT cores differ from the timing control")
    inverse = Path(__file__).with_name("av1_idct_interleaved_line.sv").read_text()
    # Keep both deck source lists and the shared lookup include intact.
    line = control[LINE].decode() + "\n// verilator lint_off DECLFILENAME\n" + inverse
    line += "// verilator lint_on DECLFILENAME\n"
    return {LINE: line.encode(), SQUARE: square_core(control[SQUARE].decode()).encode()}


def square_core(source):
    source = replace(source, "    address_t line, group;", """    address_t line, group, read_line;
    logic prefetch_vector;""")
    source = replace(source, "    assign out_last = out_valid && line == LAST_LINE && group == LAST_GROUP;", """    assign out_last = out_valid && line == LAST_LINE && group == LAST_GROUP;
    // Read the following inverse vector while the current one enters its slot.
    assign prefetch_vector = INVERSE && phase == START_VECTOR && line[1:0] != 2'd3;
    assign read_line = prefetch_vector ? line + address_t'(1) : line;""")
    source = replace(source, "        address_t vector_address, vector_lane, capture_lane;", """        address_t vector_address, read_address, vector_lane, capture_lane;""")
    source = replace(source, "        assign vector_address = is_column ? line : vector_lane;", """        assign vector_address = is_column ? line : vector_lane;
        assign read_address = is_column ? read_line : BANK - read_line;""")
    source = replace(source, "            if (phase == READ_VECTOR || phase == READ_OUTPUT) bank_read[bank] <= storage[vector_address];", """            if (phase == READ_VECTOR || phase == READ_OUTPUT || (prefetch_vector && line_ready))
                bank_read[bank] <= storage[read_address];""")
    source = replace(source, """    av1_dct_line #(.SIZE(SIZE), .INVERSE(INVERSE)) butterfly (
        .clk, .rst, .in_valid(phase == START_VECTOR), .in_ready(line_ready),
        .in_cos13(!INVERSE && SIZE == 16 && is_column), .in_samples(line_input),
        .out_valid(line_valid), .out_ready(phase == WRITE_VECTOR), .out_coeff(line_output)
    );""", """    if (INVERSE) begin : inverse
        av1_idct_interleaved_line #(.SIZE(SIZE)) butterfly (
            .clk, .rst, .in_valid(phase == START_VECTOR), .in_ready(line_ready),
            .in_samples(line_input), .out_valid(line_valid),
            .out_ready(phase == WRITE_VECTOR), .out_coeff(line_output)
        );
    end else begin : forward
        av1_dct_line #(.SIZE(SIZE)) butterfly (
            .clk, .rst, .in_valid(phase == START_VECTOR), .in_ready(line_ready),
            .in_cos13(SIZE == 16 && is_column), .in_samples(line_input),
            .out_valid(line_valid), .out_ready(phase == WRITE_VECTOR), .out_coeff(line_output)
        );
    end""")
    source = replace(source, "            START_VECTOR: if (line_ready) phase <= WRITE_VECTOR;", """            START_VECTOR: if (line_ready) begin
                if (prefetch_vector) line <= line + address_t'(1);
                else begin
                    if (INVERSE) line <= line & ~address_t'(3);
                    phase <= WRITE_VECTOR;
                end
            end""")
    source = replace(source, """                end else begin
                    if (line == LAST_LINE) is_column <= !is_column;
                    phase <= READ_VECTOR;
                end
            end
            READ_OUTPUT:""", """                end else if (!INVERSE || line[1:0] == 2'd3) begin
                    if (line == LAST_LINE) is_column <= !is_column;
                    phase <= READ_VECTOR;
                end
            end
            READ_OUTPUT:""")
    return source
