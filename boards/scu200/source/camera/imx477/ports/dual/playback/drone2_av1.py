"""Stage the second drone AV1 profile on a private copy of the Q80 encoder.

The extra diagonal raises support from 28 to 36 luma coefficients per block.
The entropy mapper skips uncommon magnitudes in the 3..14 range to offset
the cost of longer scans. The quantizer emits each mapped level to the coder,
the inverse transform and the on-chip anchor. Frame headers stay at Q80.
"""
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

INPUTS = {
    'quant_lane': '1709647365bebf91b4c6030e13e558c504ff84f22cffe2a3d9267452df695b21',
    'av1_tile_coeff_queue': '9a02aa7212eadf4ebf4b9d9424f19c66782c25bf46a9e13a9eba9396b75bfda5',
    'su65_anchor_worker': '60a2d8fe201eebe7a8b952e8ac397d8f22f33e583533874c2d035492d3ca9967',
    'su65_av1_stream': 'da4eb7214943a98c5f50ff458218448f189104e5d1c94286d5e754f58c601497',
    'anchor_blocks': '1ba0b1849551164d983ea34099ae5e27920f0a803e9553083dfb2e900570b04b',
    'anchor_store': '67da0359d89aa0d1c1f3c93eba69c5f140c3225fda7b555f8c17a02c790964ca',
}


def apply(rtl: Path):
    """Increase the retained diagonal count to eight and match the anchor and FIFO."""
    src = {}
    for name, expected in INPUTS.items():
        data = (rtl / (name + '.sv')).read_bytes()
        if sha256(data).hexdigest() != expected:
            raise ValueError(f'Expected original drone AV1 cutoff 96 before editing {name}')
        src[name] = data.decode()

    def edit(name, *pairs):
        for old, new in pairs:
            if old not in src[name]:
                raise ValueError(f'Unknown {name} template near {old!r}')
            src[name] = src[name].replace(old, new)

    # 36 signed 10-bit coefficients, in triangle order. The prefix-coded
    # anchor record now contains 38 fields including the DC and UV predictors.
    # Allocate 112 KiB on chip and keep the original overflow/rekey guard.
    for name in ('su65_anchor_worker', 'su65_av1_stream', 'anchor_blocks', 'anchor_store'):
        edit(name, ('[279:', '[359:'))
    for name in ('su65_av1_stream', 'anchor_blocks'):
        edit(name, ('22*2048', '28*2048'))
    edit('anchor_store', ('22 * 2048', '28 * 2048'), ('the 28', 'the 36'),
         ('logic [4:0] pos;', 'logic [5:0] pos;'), ('pos == 29', 'pos == 37'),
         ('At 88 KiB\n    // only 14 bits of the last word are usable',
          'At 112 KiB\n    // the final word is only partly usable'))
    edit('anchor_blocks', ('r<7', 'r<8'), ('c<7-r', 'c<8-r'), ('7*r-r*', '8*r-r*'))
    edit('av1_tile_coeff_queue', ('[69:0]', '[79:0]'), ('i<7', 'i<8'),
         ('[287:126]', '[287:144]'))
    edit('su65_anchor_worker', ('[69:0]', '[79:0]'), ('[0:6]', '[0:7]'),
         ('[287:126]', '[287:144]'), ('<7', '<8'), (' < 7', ' < 8'),
         ('7-row anchor', '8-row anchor'), ('7*r-r*', '8*r-r*'),
         ("quantized_row <= 3'(6-j)", "4'(quantized_row) <= 4'(7-j)"), ('ir_row == 6', 'ir_row == 7'),
         ('quantized_row == 6', 'quantized_row == 7'))

    # Chroma DC deadzone in *source* units. Use zero for both the transmitted
    # level and reconstructed delta so residuals and anchor pixels agree.
    # The UV ROM address is 512 | (signed_mean & 511).
    for index, value in ((1022, 'ffbfe'), (1023, 'fffff'), (513, '00401'), (514, '00802')):
        edit('su65_anchor_worker',
             (f"constant_block[{index}] = 20'h{value};", f"constant_block[{index}] = 20'h00000;"))

    # Forward-only decisions. Both inverse paths still use the exact Q80
    # steps 74/87 signalled by the unchanged headers. Costly new positions
    # get the highest deadzone so only strong texture expands the EOB.
    edit('su65_anchor_worker',
         ('round_ac=43', 'round_ac=42'), ('quant_ac=753', 'quant_ac=788'),
         ('quant_lane quantize(clk, inter, retired == 0 && j == 0, cutoff, f_result[j],',
          """wire [4:0] diagonal = 5'(retired) + 5'(j);
            wire [8:0] floor_ac = diagonal >= 7 ? 9'd300 :
                                  diagonal >= 4 ? 9'd134 : 9'd68;
            quant_lane quantize(clk, retired == 0 && j == 0,
                inter && diagonal < 7 ? {2'b0,cutoff} : floor_ac, f_result[j],"""))
    edit('quant_lane',
         ('clk, inter, dc, input logic [6:0] cutoff', 'clk, dc, input logic [8:0] cutoff'),
         ("(inter ? 18'(cutoff) : 18'd96)", "18'(cutoff)"))
    # Favor levels that terminate the current AV1 base-range group. Values
    # beyond the four groups use the standard Golomb tail unchanged.
    # Pipeline the DC flag alongside bounded and product. With sign applied
    # later, each change to a magnitude costs at most one AC step.
    edit('quant_lane', ('logic sign_qqq;', '''logic sign_qqq;
    logic dc_q, dc_qq;
    logic [13:0] mapped;
    always_comb begin
        mapped = product[29:16];
        if (!dc_qq && product[29:20] == 0) begin
            case (product[19:16])
                4'd3: mapped = 14'd2;
                4'd4, 4'd6: mapped = 14'd5;
                4'd7, 4'd9: mapped = 14'd8;
                4'd10, 4'd12: mapped = 14'd11;
                4'd13: mapped = 14'd14;
                default: ;
            endcase
        end
    end'''),
         ('quant_q <= dc ?', '''dc_q <= dc;
        dc_qq <= dc_q;
        quant_q <= dc ?'''),
         ('inverse_product <= product[29:16]', 'inverse_product <= mapped'),
         ('level_mag <= product[29:16]', 'level_mag <= mapped'))
    for name, code in src.items():
        path = rtl / (name + '.sv')
        with NamedTemporaryFile(dir=rtl, delete=False) as output:
            output.write(code.encode())
        tmp = Path(output.name)
        tmp.chmod(path.stat().st_mode & 0o777)
        tmp.replace(path)
