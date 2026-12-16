"""Print the 16x16 AC engine's frozen coefficient CDFs for Q contexts 0 and 1."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "model"))
import ac_symbols as ac


def render():
    lines = ["""`timescale 1ns/1ps
// Generated from AV2 v1.0.0 Q15 CDFs by verify/gen_ac_tables.py.
// Row bit 6 selects the Q context. The low six bits select the table.
// Index 63 is the block-specific binary distribution or a bypass bit.
module av2_ac_tables (
    input logic [6:0] row,
    input logic [14:0] binary_cdf,
    input logic [2:0] idx,
    output logic [14:0] prev, cur
);
    logic [104:0] bounds;
    always_comb begin
        case (row)"""]
    for bank, suffix in enumerate(("", "_Q1")):
        index = bank * 64
        for name in ("BASE_LF", "BASE", "LAST_LF", "LAST", "BR_LF", "BR", "EOB"):
            entries = getattr(ac, name + suffix)
            if name == "LAST":
                entries = entries[1:]
            lines.append(f"            // {name}{suffix}")
            for cdf in entries:
                parts = [f"15'd{x}" for x in reversed(cdf)]
                if len(cdf) < 7:
                    parts.insert(0, f"{15*(7-len(cdf))}'d0")
                lines.append(f"            {index}: bounds = {{" + ", ".join(parts) + "};")
                index += 1
        assert index == bank * 64 + 63
    lines.append("""            default: bounds = {90'd0,binary_cdf};
        endcase
    end
    // Adjoin implicit edges. The range coder ignores the outer edge.
    wire [134:0] padded = {15'b0, bounds, 15'b0};
    assign {cur, prev} = padded[idx*15 +: 30];
endmodule""")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.stdout.write(render())
