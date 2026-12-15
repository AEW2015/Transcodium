"""Select a key picture every 30 successful pictures in a staged quality90 tree."""
import argparse
from pathlib import Path


def apply(root):
    path = root.resolve(strict=True) / "rtl/common/av1_fixed_picture_encoder.sv"
    rtl = path.read_text()
    anchor = "    wire store_rejected = result_valid && !result_good;"
    key = "                    key <= !reference_valid;"
    if (rtl.count(anchor) != 1 or rtl.count(key) != 1 or "gop_index" in rtl
            or "av1_tile_coeff_queue #" not in rtl):
        raise ValueError("Expected an unmodified quality90 picture encoder")
    rtl = rtl.replace(anchor, anchor + """
    // Count completed good pictures once, even if RETIRE is stalled.
    // A rejected key or inter picture leaves both LAST and this index intact.
    logic [4:0] gop_index;
    always_ff @(posedge clk) begin
        if (reset) gop_index <= 5'd0;
        else if (result_valid && result_ready && result_good)
            gop_index <= gop_index == 5'd29 ? 5'd0 : gop_index + 1'b1;
    end""")
    path.write_text(rtl.replace(key, "                    key <= !reference_valid || gop_index == 5'd0;"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    apply(parser.parse_args().root)
